import json
import math
import time

from app.db import redis


async def put_location(rider_id, point):
    rider_id = str(rider_id)
    data = {**point, "rider_id": rider_id, "timestamp": time.time()}
    # One transaction, no SQL write per ping. TTL is the online authority.
    async with redis.pipeline(transaction=True) as pipe:
        pipe.geoadd("riders:geo", [point["lng"], point["lat"], rider_id])
        pipe.set(f"rider:{rider_id}:location", json.dumps(data), ex=60)
        pipe.zadd("riders:seen", {rider_id: data["timestamp"]})
        pipe.publish(f"rider:{rider_id}", json.dumps(data))
        await pipe.execute()
    return data


async def location(rider_id):
    raw = await redis.get(f"rider:{rider_id}:location") if rider_id else None
    return json.loads(raw) if raw else None


async def nearby(lat, lng, radius):
    ids = await redis.geosearch("riders:geo", longitude=lng, latitude=lat,
                               radius=radius, unit="km", sort="ASC")
    if not ids:
        return []
    live = await redis.mget([f"rider:{rid}:location" for rid in ids])
    return [rid for rid, ping in zip(ids, live) if ping]


async def prune_offline():
    # Atomic with ping transaction: never remove a rider whose fresh ping raced pruning.
    await redis.eval("""
      local ids = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, 1000)
      for _, id in ipairs(ids) do
        redis.call('ZREM', KEYS[1], id)
        redis.call('ZREM', KEYS[2], id)
      end
      return #ids
    """, 2, "riders:seen", "riders:geo", time.time()-60)


def distance_km(a, b):
    lat1, lat2 = math.radians(a["lat"]), math.radians(b["lat"])
    dlat, dlng = lat2-lat1, math.radians(b["lng"]-a["lng"])
    h = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlng/2)**2
    return 6371 * 2 * math.asin(min(1, math.sqrt(h)))


def eta_seconds(order, ping, restaurant):
    if order["status"] == "DELIVERED":
        return 0
    if order["status"] == "CANCELLED" or not ping:
        return None
    drop = {"lat": order["drop_lat"], "lng": order["drop_lng"]}
    km = distance_km(ping, drop)
    handling = 60
    if order["status"] != "PICKED_UP":
        km = distance_km(ping, restaurant) + distance_km(restaurant, drop)
        handling = 180
    # Road factor 1.3, urban travel speed 20 km/h; estimate, not live traffic routing.
    return int(km * 1.3 / 20 * 3600 + handling)
