const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
// Keep focused controls intact when polling returns unchanged data.
const rendered = new WeakMap();
function html(selector, value) {
  const element = $(selector);
  if (rendered.get(element) !== value) { element.innerHTML = value; rendered.set(element, value); }
}
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon = (name) => `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`;
const short = (id) => `#${String(id).slice(0, 8).toUpperCase()}`;
const money = (amount) => new Intl.NumberFormat('en-IN', {style:'currency', currency:'INR', maximumFractionDigits:2}).format(amount / 100);
const label = (status) => ({PLACED:'Order placed',ACCEPTED:'In the kitchen',READY:'Ready for pickup',PICKED_UP:'On the way',DELIVERED:'Delivered',CANCELLED:'Cancelled'}[status] || status);
const terminal = (o) => ['DELIVERED','CANCELLED'].includes(o?.status);
const pill = (o) => `<span class="pill ${esc(o.status)}">${esc(label(o.status))}</span>`;
const empty = (title, detail, symbol='box') => `<div class="empty">${icon(symbol)}<strong>${esc(title)}</strong><p>${esc(detail)}</p></div>`;
const KITCHEN = {lat:28.6315, lng:77.2167};
const DESTINATIONS = [{lat:28.633, lng:77.226}, {lat:28.621, lng:77.218}, {lat:28.634, lng:77.205}];
const NAMES = ['Aarav','Meera','Kabir'];
const STORAGE = 'tomato-live-workspace-v1';
const state = {session:null, orders:[], selected:null, offers:{}, feed:[], seen:new Set(), view:'overview', filter:'all', search:'', busy:false, polling:false, pinging:false, running:null, stream:null, cursors:{}, demo:false};
try { state.session = JSON.parse(sessionStorage.getItem(STORAGE)); } catch { sessionStorage.removeItem(STORAGE); }
if (!state.session?.customers?.[0]?.token || !state.session?.riders?.length || !state.session?.restaurants?.[0]?.token) state.session = null;
const customer = () => state.session?.customers[0];
const restaurant = () => state.session?.restaurants[0];
const selected = () => state.orders.find((o) => o.id === state.selected);
const riderFor = (o) => state.session?.riders.find((r) => r.id === o?.rider_id);
const riderName = (id) => { const index = state.session?.riders.findIndex((r) => r.id === id); return index >= 0 ? NAMES[index] || `Rider ${index + 1}` : 'Assigned rider'; };
const save = () => { if (state.session) sessionStorage.setItem(STORAGE, JSON.stringify(state.session)); };
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function api(path, {actor, method='GET', body, key, signal} = {}) {
  const headers = {'Accept':'application/json'};
  if (actor) headers.Authorization = `Bearer ${actor.token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (key) headers['Idempotency-Key'] = key;
  const response = await fetch(path, {method, headers, body:body === undefined ? undefined : JSON.stringify(body), signal:signal || AbortSignal.timeout(25000)});
  let data;
  try { data = await response.json(); } catch { throw new Error(`Service returned ${response.status}. Please try again.`); }
  if (!response.ok) throw new Error(data.error?.message || `Request failed (${response.status})`);
  return data;
}
function toast(message, error=false) {
  const node = document.createElement('div'); node.className = `toast${error ? ' error' : ''}`; node.textContent = message;
  $('#toasts').append(node); setTimeout(() => node.remove(), error ? 9000 : 4500);
}
function addFeed(title, detail='', key=null) {
  if (key && state.seen.has(key)) return;
  if (key) state.seen.add(key);
  state.feed.unshift({title, detail, at:new Date()}); state.feed = state.feed.slice(0, 150);
  renderFeed();
}
function merge(order) {
  const index = state.orders.findIndex((o) => o.id === order.id);
  if (index < 0) state.orders.unshift(order); else state.orders[index] = {...state.orders[index], ...order};
}
function online(r) { return r.lastPing && Date.now() - r.lastPing < 60000; }
function renderStats() {
  const current = selected();
  const eta = current?.eta_seconds;
  const values = [
    ['Active orders', state.orders.filter((o) => !terminal(o)).length, 'In your demo workspace', 'box'],
    ['Riders online', (state.session?.riders || []).filter(online).length, 'Location received within 60s', 'bike'],
    ['Delivered', state.orders.filter((o) => o.status === 'DELIVERED').length, 'A little happiness, delivered', 'check'],
    ['Selected order ETA', eta == null || terminal(current) ? '—' : `${Math.ceil(eta/60)}<small>min</small>`, current ? terminal(current) ? label(current.status) : 'Live estimate · not a guarantee' : 'Select an order to follow', 'clock'],
  ];
  html('#stats', values.map(([title,value,note,symbol]) => `<article class="stat"><div class="stat-label">${title}</div><span class="stat-icon">${icon(symbol)}</span><div class="stat-value">${value}</div><div class="stat-note">${esc(note)}</div></article>`).join(''));
  $('#nav-count').textContent = state.orders.length;
}
function renderOrders() {
  const table = (orders) => orders.length ? `<div class="table-wrap"><table><thead><tr><th>ORDER</th><th>STATUS</th><th>TOTAL</th><th>RIDER</th><th></th></tr></thead><tbody>${orders.map((o) => `<tr class="${o.id === state.selected ? 'selected-row' : ''}"><td><button class="order-link" data-order="${esc(o.id)}">${short(o.id)}</button><span class="table-sub">Tomato Kitchen</span></td><td>${pill(o)}</td><td>${money(o.total)}</td><td>${o.rider_id ? esc(riderName(o.rider_id)) : 'Not assigned'}</td><td><button class="icon-button" data-order="${esc(o.id)}" aria-label="Track order ${short(o.id)}">${icon('arrow')}</button></td></tr>`).join('')}</tbody></table></div>` : empty('The next delivery is yours.', 'Create an order to bring your workspace to life.');
  html('#recent-orders', table(state.orders.slice(0,5)));
  const filtered = state.orders.filter((o) => (state.filter === 'all' || (state.filter === 'active' ? !terminal(o) : o.status === state.filter)) && o.id.toLowerCase().includes(state.search));
  html('#all-orders', !filtered.length && state.orders.length ? empty('No matching orders.', 'Try another search or choose a different status.', 'search') : table(filtered));
}
function renderFeed() {
  const content = (items) => items.length ? items.map((item) => `<div class="feed-item"><span class="feed-icon">${icon('pulse')}</span><div><strong>${esc(item.title)}</strong><p>${esc(item.detail)}</p></div><time>${item.at.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}</time></div>`).join('') : empty('A quiet moment.', 'Your order updates will appear here.', 'pulse');
  html('#recent-activity', content(state.feed.slice(0,4)));
  html('#all-activity', content(state.feed));
  $('#event-count').textContent = `${state.feed.length} events`;
}
function offerFor(orderId) {
  for (const rider of state.session?.riders || []) {
    const offer = (state.offers[rider.id] || []).find((o) => o.order_id === orderId && Date.parse(o.expires_at) > Date.now());
    if (offer) return {rider, offer};
  }
}
function actionButton(action, text, style='primary', symbol='arrow') { return `<button class="button ${style}" data-action="${action}" ${state.busy || state.running ? 'disabled' : ''}>${icon(symbol)}${text}</button>`; }
function renderJourney() {
  const o = selected();
  if (!o) { html('#journey', `<div class="journey-top"><h2>Your delivery, closer</h2>${icon('box')}</div>${empty('From kitchen to doorstep.', 'Select or create an order to see its live progress, ETA and next steps.', 'pin')}`); return; }
  const steps = ['PLACED','ACCEPTED','READY','PICKED_UP','DELIVERED'];
  const index = steps.indexOf(o.status);
  let buttons = '';
  let hint = '';
  if (o.status === 'PLACED') buttons = o.paid ? actionButton('accept','Accept in kitchen') : actionButton('pay','Complete mock payment');
  if (o.status === 'ACCEPTED') buttons = actionButton('ready','Mark food ready');
  if (o.status === 'READY') {
    if (o.rider_id) buttons = riderFor(o) ? actionButton('pickup','Confirm pickup') : '';
    else if (offerFor(o.id)) buttons = actionButton('offer','Accept rider offer');
    else hint = 'Dispatch is looking for a nearby rider. Offers appear here automatically.';
  }
  if (o.status === 'PICKED_UP' && riderFor(o)) buttons = actionButton('deliver','Mark delivered');
  if (state.running?.id === o.id) hint = 'Simulated delivery is running. Location updates are sent every 5 seconds.';
  const eta = terminal(o) ? label(o.status) : o.eta_seconds == null ? 'Estimating…' : `${Math.ceil(o.eta_seconds / 60)} min`;
  html('#journey', `<div class="journey-top"><h2>Delivery spotlight</h2>${pill(o)}</div><div class="journey-id">${short(o.id)}</div><div class="journey-meta">Tomato Kitchen · ${money(o.total)} · ${o.paid ? 'Paid' : 'Payment pending'}</div><div class="eta-box">${icon(terminal(o) ? 'check' : 'clock')}<div><strong>${esc(eta)}</strong><small>${terminal(o) ? 'Journey complete' : o.rider_id ? `${esc(riderName(o.rider_id))} · ${o.rider_online ? 'location live' : 'location unavailable'}` : 'Estimated arrival at your doorstep'}</small></div></div><ol class="timeline">${steps.map((step,i) => `<li class="${i < index ? 'done' : i === index ? 'current' : ''}"><span class="timeline-dot">${i < index ? icon('check') : ''}</span>${esc(label(step))}</li>`).join('')}</ol><div class="journey-actions">${buttons}${!terminal(o) && !state.running ? actionButton('run','Run delivery','secondary','play') : ''}${state.running?.id === o.id ? '<button class="button secondary" data-action="stop">Stop simulation</button>' : ''}</div>${hint ? `<p class="hint">${hint}</p>` : ''}<div class="journey-tools"><button class="text-button" data-action="support">${icon('chat')}Ask support</button>${['PLACED','ACCEPTED','READY'].includes(o.status) ? `<button class="text-button" data-action="cancel" ${state.busy || state.running ? 'disabled' : ''}>Cancel order</button>` : '<span class="hint">Real-time order data</span>'}</div>`);
}
function renderMap() {
  const o = selected();
  const riders = state.session?.riders || [];
  const points = [KITCHEN, ...riders.map((r) => r.position || KITCHEN)];
  if (o) points.push({lat:o.drop_lat,lng:o.drop_lng});
  if (o?.rider_location) points.push(o.rider_location);
  const minLat = Math.min(...points.map((p) => p.lat)) - .003;
  const maxLat = Math.max(...points.map((p) => p.lat)) + .003;
  const minLng = Math.min(...points.map((p) => p.lng)) - .004;
  const maxLng = Math.max(...points.map((p) => p.lng)) + .004;
  const project = (p) => ({x:80 + (p.lng-minLng)/(maxLng-minLng)*640,y:350 - (p.lat-minLat)/(maxLat-minLat)*270});
  const marker = (p, color, text, title) => { const {x,y} = project(p); return `<g class="map-marker" transform="translate(${x},${y})"><title>${esc(title)} · ${p.lat.toFixed(5)}, ${p.lng.toFixed(5)}</title><circle r="23" fill="${color}" opacity=".12"/><circle r="15" fill="${color}" stroke="white" stroke-width="3" filter="url(#shadow)"/><text text-anchor="middle" y="4">${esc(text)}</text></g>`; };
  let markers = state.session ? marker(KITCHEN,'#e85c43','K','Tomato Kitchen') : '';
  markers += riders.filter(online).map((r,i) => marker(r.id === o?.rider_id && o.rider_location ? o.rider_location : r.position || KITCHEN,'#4d734c',String(i+1),riderName(r.id))).join('');
  if (o?.rider_location && !riderFor(o)) markers += marker(o.rider_location,'#4d734c','R','Assigned rider');
  let route = '';
  if (o) {
    const drop = {lat:o.drop_lat,lng:o.drop_lng};
    markers += marker(drop,'#647fa5','H','Drop-off');
    const start = project(o.rider_location || KITCHEN), end = project(drop);
    route = `<path class="route-line" d="M${start.x},${start.y} L${(start.x+end.x)/2},${start.y} L${(start.x+end.x)/2},${end.y} L${end.x},${end.y}"/>`;
  }
  $('#map-routes').innerHTML = route; $('#map-markers').innerHTML = markers;
  $('#map-caption').textContent = !state.session ? 'Start a demo to see riders on the map' : o ? `${short(o.id)} · ${label(o.status)}` : `${riders.filter(online).length} demo riders online`;
}
function renderRiders() {
  html('#rider-cards', (state.session?.riders || []).map((r,i) => {
    const offers = (state.offers[r.id] || []).filter((of) => Date.parse(of.expires_at) > Date.now());
    const active = state.orders.filter((o) => o.rider_id === r.id && !terminal(o));
    const load = active.length + offers.length;
    return `<article class="panel rider-card"><div class="rider-head"><span class="rider-avatar">${icon('bike')}</span><div><h2>${NAMES[i] || `Rider ${i+1}`}</h2><p>${short(r.id)}</p></div><span class="pill ${online(r) ? 'DELIVERED' : 'neutral'}">${online(r) ? 'Online' : 'Offline'}</span></div><div class="capacity"><span style="width:${Math.min(100,load/r.capacity*100)}%"></span></div><div class="rider-details"><span>${load} / ${r.capacity} slots in this session</span><span>${offers.length} pending offers</span></div>${offers.map((of) => `<div class="offer"><strong>New offer · ${short(of.order_id)}</strong><small>Expires ${new Date(of.expires_at).toLocaleTimeString()}</small><button class="button secondary" data-offer="${esc(of.offer_id)}" data-rider="${esc(r.id)}" ${state.busy || state.running ? 'disabled' : ''}>Accept delivery ${icon('arrow')}</button></div>`).join('')}${active.map((o) => `<div class="offer"><button class="order-link" data-order="${esc(o.id)}">${short(o.id)} · ${label(o.status)}</button></div>`).join('')}${!offers.length && !active.length ? '<div class="rider-empty">Ready for the next delivery.</div>' : ''}</article>`;
  }).join('') || empty('Meet your delivery crew.', 'Start a demo workspace to bring three riders online.', 'bike'));
}
function render() {
  $('#welcome').hidden = !!state.session; $('#session-strip').hidden = !state.session;
  $('#new-order').disabled = !state.session || state.busy;
  $('#reset-session').disabled = state.busy || !!state.running;
  renderStats(); renderOrders(); renderJourney(); renderMap(); renderRiders(); renderFeed();
}
function showView(view) {
  if (!['overview','orders','riders','activity'].includes(view)) return;
  state.view = view;
  $$('.view-panel').forEach((el) => el.hidden = el.id !== `${view}-view`);
  $$('.sidebar [data-view]').forEach((el) => { el.classList.toggle('active', el.dataset.view === view); if (el.dataset.view === view) el.setAttribute('aria-current','page'); else el.removeAttribute('aria-current'); });
  const titles = {overview:['Good food. On the move.','A little less waiting. A lot more visibility.'],orders:['Every order has a story.','From placed to delivered, keep every chapter in view.'],riders:['The people on the move.','Keep your crew connected and deliveries flowing.'],activity:['A pulse on every delivery.','The latest moments from your workspace.']};
  $('#page-title').textContent = titles[view][0]; $('#page-subtitle').textContent = titles[view][1];
  $('#breadcrumb').textContent = view[0].toUpperCase()+view.slice(1);
  $('#sidebar').classList.remove('open'); $('#menu-toggle').setAttribute('aria-expanded','false');
}
async function refresh() {
  if (!state.session || state.polling) return;
  state.polling = true; const session = state.session;
  try {
    const results = await Promise.all([api('/api/orders', {actor:customer()}), ...session.riders.map((r) => api(`/api/riders/${r.id}/offers`, {actor:r}))]);
    if (state.session !== session) return;
    const old = new Map(state.orders.map((o) => [o.id,o]));
    state.orders = results[0].orders.map((o) => ({...old.get(o.id),...o}));
    session.riders.forEach((r,i) => state.offers[r.id] = results[i+1].offers);
    if (!state.selected && state.orders.length) selectOrder(state.orders[0].id, false);
    if (state.selected) {
      const order = await api(`/api/orders/${state.selected}`, {actor:customer()});
      if (state.session === session) merge(order);
    }
    render();
  } finally { state.polling = false; }
}
async function pingRiders() {
  if (!state.session || state.pinging || !$('#rider-heartbeats').checked || document.hidden) return;
  state.pinging = true; const session = state.session;
  try {
    await Promise.allSettled(session.riders.map(async (r) => { await api(`/api/riders/${r.id}/location`, {actor:r,method:'POST',body:r.position || KITCHEN}); if (state.session === session) r.lastPing = Date.now(); }));
    if (state.session === session) { save(); renderStats(); renderMap(); renderRiders(); }
  } finally { state.pinging = false; }
}
function selectOrder(id, navigate=true) {
  state.selected = id; if (navigate) showView('overview'); render();
  state.stream?.abort(); const controller = new AbortController(); state.stream = controller;
  followOrder(id, controller).catch((error) => { if (error.name !== 'AbortError') toast(error.message,true); });
}
async function followOrder(id, controller) {
  const session = state.session;
  while (!controller.signal.aborted && state.session === session) {
    try {
      const response = await fetch(`/api/orders/${id}/track`, {headers:{Authorization:`Bearer ${session.customers[0].token}`, 'Last-Event-ID':String(state.cursors[id] || 0)}, signal:controller.signal});
      if (!response.ok || !response.body) throw new Error(`Tracking unavailable (${response.status})`);
      const reader = response.body.getReader(), decoder = new TextDecoder(); let buffer = '';
      try {
        while (true) {
          const {value,done} = await reader.read(); if (done) break;
          buffer += decoder.decode(value,{stream:true}).replace(/\r/g,'');
          let boundary;
          while ((boundary = buffer.indexOf('\n\n')) >= 0) {
            const block = buffer.slice(0,boundary); buffer = buffer.slice(boundary+2);
            let type = '', data = '', eventId = 0;
            for (const line of block.split('\n')) { if (line.startsWith('event:')) type = line.slice(6).trim(); if (line.startsWith('data:')) data += line.slice(5).trim(); if (line.startsWith('id:')) eventId = Number(line.slice(3)); }
            if (!data || controller.signal.aborted) continue;
            const event = JSON.parse(data);
            if (type === 'tracking') { merge(event); render(); }
            else { addFeed(type === 'status' ? label(event.data.status) : type === 'payment' ? 'Mock payment confirmed' : type === 'assigned' ? 'Rider assigned' : type.replaceAll('_',' '), short(id), `event-${eventId}`); }
            if (eventId) state.cursors[id] = eventId;
          }
        }
      } finally { reader.releaseLock(); }
      if (terminal(state.orders.find((o) => o.id === id))) return;
    } catch (error) { if (controller.signal.aborted) return; if (state.selected === id) $('#map-caption').textContent = 'Reconnecting live tracking…'; }
    await sleep(3000);
  }
}
async function change(o, status) {
  const actor = ['PICKED_UP','DELIVERED'].includes(status) ? riderFor(o) : restaurant();
  if (!actor) throw new Error('This rider belongs to another session. Wait for a demo rider offer.');
  merge(await api(`/api/orders/${o.id}/status`, {actor,method:'POST',body:{status}})); render();
}
async function acceptOffer(rider, offer) {
  await api(`/api/riders/${rider.id}/offers/${offer.offer_id}/accept`, {actor:rider,method:'POST'});
  state.offers[rider.id] = (state.offers[rider.id] || []).filter((item) => item.offer_id !== offer.offer_id);
  merge(await api(`/api/orders/${offer.order_id}`, {actor:customer()})); render();
}
async function perform(action) {
  const o = selected(); if (!o) return;
  if (action === 'support') { $('#support-answer').hidden = true; $('#support-dialog').dataset.order = o.id; $('#support-dialog').showModal(); return; }
  if (action === 'stop') { if (state.running) state.running.stopped = true; toast('Simulation stopping. The order stays at its current stage.'); return; }
  if (state.busy || state.running) return;
  if (action === 'run') { runDelivery(o.id); return; }
  state.busy = true; render();
  try {
    if (action === 'pay') { await api(`/api/eval/orders/${o.id}/pay`,{actor:customer(),method:'POST'}); merge(await api(`/api/orders/${o.id}`,{actor:customer()})); }
    else if (action === 'offer') { const match = offerFor(o.id); if (!match) throw new Error('Offer expired. Waiting for the next rider.'); await acceptOffer(match.rider,match.offer); }
    else await change(o, {accept:'ACCEPTED',ready:'READY',pickup:'PICKED_UP',deliver:'DELIVERED',cancel:'CANCELLED'}[action]);
    await refresh();
  } catch (error) { toast(error.message,true); } finally { state.busy = false; render(); }
}
async function runDelivery(id) {
  const run = {id, stopped:false}; state.running = run; render();
  const check = () => { if (run.stopped || state.running !== run || !state.session) throw new Error('Simulation stopped. You can resume this order at any time.'); };
  const get = async () => { check(); const o = await api(`/api/orders/${id}`,{actor:customer()}); check(); merge(o); render(); return o; };
  try {
    let o = await get();
    if (o.status === 'PLACED') {
      if (!o.paid) { await api(`/api/eval/orders/${id}/pay`, {actor:customer(),method:'POST'}); check(); }
      await change(o,'ACCEPTED'); await sleep(1800); o = await get();
    }
    if (o.status === 'ACCEPTED') { await change(o,'READY'); o = await get(); }
    if (o.status === 'READY' && !o.rider_id) {
      const deadline = Date.now()+65000;
      while (!o.rider_id && Date.now() < deadline) {
        check(); await pingRiders(); await refresh(); check();
        const match = offerFor(id);
        if (match) { try { await acceptOffer(match.rider,match.offer); } catch (error) { if (!error.message.toLowerCase().includes('expir')) throw error; } }
        await sleep(1500); o = await get();
      }
      if (!o.rider_id) throw new Error('No rider accepted yet. Leave this order open and try again when an offer arrives.');
    }
    if (terminal(o)) return;
    const rider = riderFor(o); if (!rider) throw new Error('An external rider owns this delivery. Its next update will appear live.');
    if (o.status === 'READY') { check(); await change(o,'PICKED_UP'); }
    const start = {...rider.position || KITCHEN};
    for (let step=1; step<=6; step++) {
      await sleep(5000); check();
      const position = {lat:start.lat+(o.drop_lat-start.lat)*step/6,lng:start.lng+(o.drop_lng-start.lng)*step/6};
      await api(`/api/riders/${rider.id}/location`,{actor:rider,method:'POST',body:position}); check();
      rider.position = position; rider.lastPing = Date.now(); save(); renderMap();
    }
    o = await get(); if (o.status === 'PICKED_UP') { await change(o,'DELIVERED'); toast('Delivered. Another happy doorstep!'); }
  } catch (error) { toast(error.message,!run.stopped); }
  finally { if (state.running === run) state.running = null; render(); }
}

$('#start-demo').addEventListener('click',async () => {
  if (state.busy) return; state.busy = true; $('#start-demo').disabled = true; $('#start-demo').textContent = 'Opening workspace…';
  try {
    const session = await api('/api/eval/actors',{method:'POST',body:{riders:3,restaurants:1,customers:1,near:KITCHEN,rider_capacity:2}});
    session.riders.forEach((r,i) => { r.position = {lat:KITCHEN.lat+.001*(i+1),lng:KITCHEN.lng-.001*(i+1)}; r.lastPing = Date.now(); });
    state.session = session; save(); addFeed('Workspace ready','1 kitchen · 3 riders · endless possibilities'); await pingRiders(); await refresh(); toast('Your demo workspace is ready. Create your first order.');
  } catch (error) { toast(error.message,true); }
  finally { state.busy = false; $('#start-demo').disabled = false; $('#start-demo').innerHTML = `Start demo${icon('arrow')}`; render(); }
});
$('#reset-session').addEventListener('click',() => {
  if (state.busy || state.running) return;
  state.stream?.abort(); if (state.running) state.running.stopped = true;
  state.running = null; state.session = null; state.orders = []; state.selected = null; state.offers = {}; state.feed = []; state.seen.clear(); state.cursors = {};
  sessionStorage.removeItem(STORAGE); showView('overview'); render(); toast('Session ended. Existing orders remain on the backend.');
});
let draftKey = null;
$('#new-order').addEventListener('click',() => { if (!state.session) return; draftKey = crypto.randomUUID(); $('#order-error').textContent = ''; $('#order-dialog').showModal(); });
$('#order-form').addEventListener('submit',async (event) => {
  event.preventDefault(); if (state.busy || !state.session) return;
  const form = new FormData(event.target); state.busy = true; $('#submit-order').disabled = true; $('#order-error').textContent = '';
  try {
    const o = await api('/api/orders',{actor:customer(),method:'POST',key:draftKey,body:{restaurant_id:restaurant().id,total:Math.round(Number(form.get('amount'))*100),delivery_location:DESTINATIONS[Number(form.get('destination'))]}});
    merge(o); $('#order-dialog').close(); selectOrder(o.id);
    if (form.get('pay')) { try { await api(`/api/eval/orders/${o.id}/pay`,{actor:customer(),method:'POST'}); } catch (error) { toast(`Order created; payment pending: ${error.message}`,true); } }
    await refresh(); toast('Order placed. The kitchen is ready for its next step.');
  } catch (error) { $('#order-error').textContent = error.message; }
  finally { state.busy = false; $('#submit-order').disabled = false; render(); }
});
$('#support-form').addEventListener('submit',async (event) => {
  event.preventDefault(); const button = event.target.querySelector('button[type=submit]'); button.disabled = true;
  const output = $('#support-answer'); output.hidden = false; output.textContent = 'Checking the latest order data…';
  try { const answer = await api('/api/support/ask',{actor:customer(),method:'POST',body:{order_id:$('#support-dialog').dataset.order,question:$('#support-question').value}}); output.textContent = answer.answer; const source = document.createElement('small'); source.textContent = `${answer.engine === 'openai-tools' ? 'AI tool routing' : 'Grounded tools'} · ${answer.facts.status} · ${answer.facts.delay.reason.replaceAll('_',' ').toLowerCase()}`; output.append(source); }
  catch (error) { output.textContent = error.message; } finally { button.disabled = false; }
});
document.addEventListener('click',async (event) => {
  if (!event.target.closest('#sidebar, #menu-toggle') && $('#sidebar').classList.contains('open')) {
    $('#sidebar').classList.remove('open'); $('#menu-toggle').setAttribute('aria-expanded','false');
  }
  const target = event.target.closest('button'); if (!target) return;
  if (target.dataset.view) showView(target.dataset.view);
  if (target.dataset.close) $(`#${target.dataset.close}`).close();
  if (target.dataset.order) selectOrder(target.dataset.order);
  if (target.dataset.action) perform(target.dataset.action);
  if (target.dataset.question) { $('#support-question').value = target.dataset.question; $('#support-form').requestSubmit(); }
  if (target.dataset.filter) { state.filter = target.dataset.filter; $$('#order-tabs .tab').forEach((el) => el.classList.toggle('active', el === target)); renderOrders(); }
  if (target.dataset.offer && !state.busy && !state.running) {
    const rider = state.session?.riders.find((r) => r.id === target.dataset.rider); const offer = state.offers[rider?.id]?.find((o) => o.offer_id === target.dataset.offer);
    if (!rider || !offer) return; state.busy = true; render();
    try { await acceptOffer(rider,offer); await refresh(); toast('Delivery accepted.'); } catch (error) { toast(error.message,true); } finally { state.busy = false; render(); }
  }
});
$('#order-search').addEventListener('input',(event) => { state.search = event.target.value.trim().replace(/^#/,'').toLowerCase(); renderOrders(); });
$('#menu-toggle').addEventListener('click',() => { const open = $('#sidebar').classList.toggle('open'); $('#menu-toggle').setAttribute('aria-expanded',String(open)); });
$('#center-map').addEventListener('click',renderMap);
$('#rider-heartbeats').addEventListener('change',() => { if ($('#rider-heartbeats').checked) pingRiders(); else toast('Pings paused. Riders go offline after 60 seconds of silence.'); });
document.addEventListener('keydown',(event) => { if (event.key === 'Escape') { $('#sidebar').classList.remove('open'); $('#menu-toggle').setAttribute('aria-expanded','false'); } });
async function health() {
  try { await api('/health'); $('#connection').classList.remove('offline'); $('#connection').innerHTML = '<span class="tiny-dot"></span>Systems live'; }
  catch { $('#connection').classList.add('offline'); $('#connection').innerHTML = '<span class="tiny-dot"></span>Reconnecting'; }
}
render(); health();
api('/api/ui/config').then((config) => { state.demo = config.demo_enabled; if (!config.demo_enabled) { $('#start-demo').disabled = true; $('#start-demo').textContent = 'Demo is disabled'; } }).catch(() => toast('The server may be waking up. Try Start demo again shortly.',true));
if (state.session) { pingRiders(); refresh().catch((error) => toast(`${error.message}. If your session expired, end it and start a new demo.`,true)); }
setInterval(() => { if (!document.hidden) { pingRiders(); refresh().catch(() => {}); } },5000);
setInterval(() => { if (!document.hidden) health(); },30000);
document.addEventListener('visibilitychange',() => { if (!document.hidden) { pingRiders(); refresh().catch(() => {}); health(); } });
