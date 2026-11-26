const $ = (id) => document.getElementById(id);
const status = $('status');
const form = $('create');
const campaign = $('campaign');
const streams = $('streams');
let catalog;
let pending = false;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function options(select, items, placeholder = '') {
  const values = items.map(({id, name}) => new Option(name, id));
  select.replaceChildren(...(placeholder ? [new Option(placeholder, '')] : []), ...values);
}

function report(message = '', error = false) {
  status.textContent = message;
  status.hidden = !message;
  status.classList.toggle('error', error);
}

async function api(path, method = 'GET', data) {
  const response = await fetch(`/api${path}`, {
    method,
    headers: data === undefined ? undefined : {'Content-Type': 'application/json'},
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) {
    const message = Array.isArray(result.detail) ? 'Проверьте значения в форме.' : result.detail;
    throw new Error(message || `Ошибка HTTP ${response.status}`);
  }
  return result;
}

async function run(task) {
  if (pending) return;
  pending = true;
  campaign.disabled = true;
  document.querySelector('main').setAttribute('aria-busy', 'true');
  try {
    report();
    await task();
  } catch (error) {
    report(error instanceof Error ? error.message : 'Ошибка запроса.', true);
  } finally {
    pending = false;
    campaign.disabled = false;
    document.querySelector('main').removeAttribute('aria-busy');
  }
}

function button(label, action, className) {
  const node = element('button', label, className);
  node.type = 'button';
  node.addEventListener('click', action);
  return node;
}

function offerLabel(id) {
  const offer = catalog.offers.find((item) => item.id === id);
  return offer ? `${offer.name} · #${id}` : `Оффер #${id}`;
}

function change(id, stream, operation, action, offerId) {
  return run(async () => {
    const data = action ? {action, offer_id: offerId} : undefined;
    const updated = await api(`/campaigns/${id}/streams/${stream.id}/${operation}`, 'POST', data);
    const row = document.getElementById(`stream-${stream.id}`);
    if (row && campaign.value === id) row.replaceWith(renderStream(id, updated));
    if (operation === 'publish') report('Изменения сохранены.');
    if (operation === 'cancel') report('Черновик отменён.');
  });
}

function renderStream(id, stream) {
  const panel = element('article', undefined, stream.dirty ? 'stream dirty' : 'stream');
  panel.id = `stream-${stream.id}`;
  const heading = element('div', undefined, 'stream-heading');
  heading.append(element('h3', stream.name));
  if (stream.dirty) heading.append(element('span', 'Черновик', 'badge'));
  panel.append(heading);
  if (!stream.editable) return panel;

  const table = element('table');
  const header = table.createTHead().insertRow();
  for (const title of ['Оффер', 'Доля', 'Действия']) header.append(element('th', title));
  const body = table.createTBody();
  const edit = (action, offerId) => change(id, stream, 'edit', action, offerId);
  for (const offer of stream.offers) {
    const row = body.insertRow();
    if (!offer.active) row.className = 'archived';
    row.insertCell().textContent = offerLabel(offer.id);
    row.insertCell().textContent = `${offer.share}%`;
    const actions = element('div', undefined, 'offer-actions');
    if (offer.active) {
      actions.append(
        button(offer.pinned ? 'Открепить' : 'Закрепить', () => edit(offer.pinned ? 'unpin' : 'pin', offer.id)),
        button('Убрать', () => edit('remove', offer.id)),
      );
    } else {
      actions.append(button('Вернуть', () => edit('restore', offer.id)));
    }
    row.insertCell().append(actions);
  }
  if (stream.offers.length) {
    const wrap = element('div', undefined, 'table-wrap');
    wrap.append(table);
    panel.append(wrap);
  } else {
    panel.append(element('p', 'В потоке пока нет офферов.'));
  }

  const tools = element('div', undefined, 'toolbar');
  const search = element('input');
  search.type = 'search';
  search.placeholder = 'Название или ID';
  search.setAttribute('aria-label', 'Поиск оффера');
  const select = element('select');
  select.setAttribute('aria-label', 'Выбрать оффер');
  const listed = new Set(stream.offers.map((offer) => offer.id));
  const available = catalog.offers.filter((offer) => !listed.has(offer.id));
  const add = button('Добавить', () => edit('add', Number(select.value)));
  function filterOffers() {
    const query = search.value.trim().toLowerCase();
    const results = available.filter((offer) => `${offer.name} ${offer.id}`.toLowerCase().includes(query));
    options(select, results.map((offer) => ({...offer, name: offerLabel(offer.id)})));
    add.disabled = !results.length;
  }
  filterOffers();
  search.addEventListener('input', filterOffers);
  tools.append(search, select, add);
  panel.append(tools);

  if (stream.dirty) {
    const controls = element('div', undefined, 'toolbar');
    controls.append(
      button('Сохранить изменения', () => change(id, stream, 'publish'), 'primary'),
      button('Отменить черновик', () => change(id, stream, 'cancel')),
    );
    panel.append(controls);
  }
  return panel;
}

async function renderCampaign() {
  const id = campaign.value;
  if (!id) {
    streams.replaceChildren(element('p', 'Создайте или выберите кампанию.'));
    return;
  }
  const rows = await api(`/campaigns/${id}/streams`);
  streams.replaceChildren(...rows.map((row) => renderStream(id, row)));
  if (!rows.length) streams.append(element('p', 'У кампании пока нет потоков.'));
}

async function refreshCampaigns(selected) {
  const rows = await api('/campaigns');
  options(campaign, rows.map(({id, name, remote_id}) => ({id, name: remote_id ? `${name} · #${remote_id}` : name})), 'Выберите кампанию');
  if (selected) campaign.value = String(selected);
  await renderCampaign();
}

async function refreshRemote() {
  options($('remote'), await api('/remote-campaigns'), 'Выберите кампанию');
}

campaign.addEventListener('change', () => run(renderCampaign));
$('pull').addEventListener('click', () => run(async () => {
  const id = $('remote').value;
  if (!id) return;
  const row = await api(`/remote-campaigns/${id}`, 'POST');
  await refreshCampaigns(row.id);
  report('Потоки загружены.');
}));

form.addEventListener('submit', (event) => {
  event.preventDefault();
  run(async () => {
    const data = Object.fromEntries(new FormData(form));
    const body = {name: data.name, countries: data.geo.split(',').map((value) => value.trim()).filter(Boolean)};
    for (const key of ['offer_id', 'domains', 'groups', 'sources']) body[key] = Number(data[key]);
    const row = await api('/campaigns', 'POST', body);
    await refreshCampaigns(row.id);
    if (catalog.mode === 'emulator') await refreshRemote();
    form.elements.name.value = catalog.prefix;
    report('Кампания создана.');
  });
});

run(async () => {
  catalog = await api('/catalog');
  $('mode').textContent = catalog.mode === 'emulator' ? 'Эмулятор Keitaro' : 'Локальная демонстрация';
  form.elements.name.value = catalog.prefix;
  for (const key of ['domains', 'groups', 'sources']) options(form.elements[key], catalog[key]);
  options(form.elements.offer_id, catalog.offers.map((offer) => ({...offer, name: offerLabel(offer.id)})));
  await refreshCampaigns();
  if (catalog.mode === 'emulator') {
    $('remote-form').hidden = false;
    await refreshRemote();
  }
});
