const $ = (selector) => document.querySelector(selector);
const size = 12;
let auth = '', metric = 'checkouts', activityOffset = 0, auditOffset = 0;
let dashboardRequest = 0, activityRequest = 0, auditRequest = 0;
const dateFormatter = new Intl.DateTimeFormat('en-CA', {timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit'});
const timeFormatter = new Intl.DateTimeFormat('en-US', {timeZone: 'America/New_York', dateStyle: 'short', timeStyle: 'medium'});
$('#day').value = dateFormatter.format(new Date());

function node(tag, text) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  return item;
}

function notice(message = '', level = 'success') {
  const target = $('#notice');
  target.textContent = message;
  target.dataset.level = level;
  target.hidden = !message;
}

async function request(path, body) {
  const response = await fetch(`/api/${path}`, {
    headers: {Authorization: auth, ...(body ? {'Content-Type': 'application/json', 'X-Koha-Request': 'web'} : {})},
    ...(body ? {method: 'POST', body: JSON.stringify(body)} : {}),
  });
  const data = await response.json().catch(() => ({message: 'The service returned an unreadable response.', level: 'critical'}));
  if (!response.ok) throw Object.assign(new Error(data.message), {level: data.level});
  return data;
}

function run(action) {
  return async (event) => {
    event?.preventDefault();
    notice();
    try { await action(event); } catch (error) { notice(error.message || 'Request failed.', error.level || 'critical'); }
  };
}

$('#login-form').addEventListener('submit', run(async (event) => {
  const data = new FormData(event.currentTarget);
  const credentials = new TextEncoder().encode(`${data.get('account')}:${data.get('password')}`);
  auth = `Basic ${btoa(String.fromCharCode(...credentials))}`;
  const session = await request('session');
  if (!session.length) throw new Error('This login has no active library role.');
  const roles = new Set(session.map((row) => row.RoleCode));
  $('[data-tab="circulation"]').hidden = !roles.has('PATRON');
  $('#review-attempts').hidden = !roles.has('AUDITOR');
  if (roles.has('AUDITOR')) {
    $('[data-tab="dashboard"]').hidden = true;
    $('[data-tab="workflow"]').hidden = true;
  }
  $('#operator').textContent = session[0].DisplayName;
  $('#login').hidden = true;
  $('#operations').hidden = false;
  $('#signout').hidden = false;
  $('#login-form').reset();
  if (roles.has('AUDITOR')) $('[data-tab="audit"]').click();
  else await dashboard();
}));
$('#signout').addEventListener('click', () => location.reload());

for (const tab of document.querySelectorAll('[data-tab]')) {
  tab.addEventListener('click', run(async () => {
    for (const other of document.querySelectorAll('[data-tab]')) {
      other.removeAttribute('aria-current');
      $(`#${other.dataset.tab}`).hidden = other !== tab;
    }
    tab.setAttribute('aria-current', 'page');
    if (tab.dataset.tab === 'circulation') await circulation(0);
  }));
}

function display(value) {
  if (value == null) return '—';
  if (typeof value === 'string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d/.test(value)) {
    return timeFormatter.format(new Date(value));
  }
  if (typeof value === 'string' && value.startsWith('{')) {
    try { return Object.entries(JSON.parse(value)).map(([key,val]) => `${key}: ${val ?? '—'}`).join(' · '); } catch { return value; }
  }
  return String(value);
}

function renderPage(target, page, change, rowAction) {
  target.replaceChildren();
  if (page.rows.length) {
    const wrapper = node('div'); wrapper.className = 'grid';
    wrapper.tabIndex = 0; wrapper.setAttribute('aria-label', 'Scrollable results');
    const table = node('table'), head = node('thead'), labels = node('tr'), body = node('tbody');
    const columns = Object.keys(page.rows[0]);
    for (const column of columns) {
      const th = node('th', column.replace(/([a-z])([A-Z])/g, '$1 $2')); th.scope = 'col'; labels.append(th);
    }
    if (rowAction) labels.append(node('th', 'Action'));
    head.append(labels); table.append(head, body); wrapper.append(table); target.append(wrapper);
    for (const row of page.rows) {
      const tr = node('tr');
      for (const column of columns) tr.append(node('td', display(row[column])));
      if (rowAction) {
        const action = node('td'); action.append(rowAction(row)); tr.append(action);
      }
      body.append(tr);
    }
  } else target.append(node('p', 'No matching records are visible.'));
  if (!change) return;
  const pages = node('div'); pages.className = 'pagination';
  const previous = node('button', 'Previous'), next = node('button', 'Next');
  previous.disabled = !page.offset; next.disabled = !page.hasNext;
  previous.addEventListener('click', run(() => change(page.offset - size)));
  next.addEventListener('click', run(() => change(page.offset + size)));
  pages.append(previous, node('span', `Page ${page.offset / size + 1}`), next); target.append(pages);
}

async function dashboard() {
  const serial = ++dashboardRequest;
  const day = $('#day').value;
  const data = await request(`dashboard?day=${encodeURIComponent(day)}`);
  if (serial !== dashboardRequest) return;
  $('#metrics').replaceChildren();
  for (const item of data.metrics) {
    const button = node('button'); button.dataset.metric = item.key;
    button.append(node('span', item.label), node('strong', item.count));
    button.addEventListener('click', run(async () => { metric = item.key; await activity(0); }));
    $('#metrics').append(button);
  }
  await activity(0);
}

async function activity(offset) {
  const serial = ++activityRequest;
  activityOffset = offset;
  for (const button of document.querySelectorAll('[data-metric]')) {
    const selected = button.dataset.metric === metric;
    button.setAttribute('aria-pressed', selected);
    if (selected) $('#metric-title').textContent = button.firstChild.textContent;
  }
  const target = $('#activity-table'); target.textContent = 'Loading records…';
  const page = await request(`${metric}?day=${encodeURIComponent($('#day').value)}&offset=${activityOffset}&limit=${size}`)
    .catch((error) => { if (serial === activityRequest) target.textContent = 'Records could not be loaded.'; throw error; });
  if (serial === activityRequest) renderPage(target, page, activity);
}
$('#day').addEventListener('change', run(dashboard));

async function audit(id, offset) {
  const serial = ++auditRequest;
  auditOffset = offset;
  const target = $('#audit-table'); target.textContent = 'Loading history…';
  const page = await request(`audit?id=${id}&offset=${auditOffset}&limit=${size}`)
    .catch((error) => { if (serial === auditRequest) target.textContent = 'History could not be loaded.'; throw error; });
  if (serial === auditRequest) renderPage(target, page, (next) => audit(id, next));
}
$('#audit-search').addEventListener('submit', run((event) => audit(Number(new FormData(event.currentTarget).get('id')), 0)));

async function attempts(offset) {
  const serial = ++auditRequest;
  const page = await request(`rejected-attempts?offset=${offset}&limit=${size}`);
  if (serial === auditRequest) renderPage($('#audit-table'), page, attempts);
}
$('#review-attempts').addEventListener('click', run(() => attempts(0)));

async function circulation(offset, loanOffset = 0) {
  const copies = $('#circulation-copies'), loans = $('#circulation-loans');
  copies.textContent = 'Loading available copies…';
  const result = await request(`circulation?offset=${offset}&loanOffset=${loanOffset}&limit=${size}`).catch((error) => {
    copies.textContent = 'Available copies could not be loaded.';
    throw error;
  });
  renderPage(copies, result.copies, (next) => circulation(next, loanOffset), (copy) => {
    const button = node('button', 'Check out');
    button.setAttribute('aria-label', `Check out copy ${copy.BookCopyID}`);
    button.addEventListener('click', run(async () => {
      button.disabled = true;
      try {
        const data = await request('checkout', {copy: copy.BookCopyID, library: copy.CurrentLibraryID});
        await circulation(0);
        await dashboard();
        notice(`Checkout saved as loan ${data.LoanID}.`);
      } finally { button.disabled = false; }
    }));
    return button;
  });
  renderPage(loans, result.loans, (next) => circulation(offset, next), (loan) => {
    const form = node('form'); form.className = 'return-form';
    const select = node('select');
    select.setAttribute('aria-label', `Return library for loan ${loan.LoanID}`);
    for (const library of result.libraries) {
      const option = node('option', library.LibraryName);
      option.value = library.LibraryID;
      option.selected = library.LibraryID === loan.CheckoutLibraryID;
      select.append(option);
    }
    const button = node('button', 'Return');
    button.setAttribute('aria-label', `Return loan ${loan.LoanID}`);
    form.append(select, button);
    form.addEventListener('submit', run(async () => {
      button.disabled = true;
      try {
        await request('return', {loan: loan.LoanID, library: Number(select.value)});
        await circulation(offset);
        await dashboard();
        notice(`Return saved for loan ${loan.LoanID}.`);
      } finally { button.disabled = false; }
    }));
    return form;
  });
}
$('#load-circulation').addEventListener('click', run(() => circulation(0)));

function fieldInput(field) {
  const label = node('label', field.Label), input = node(field.FieldType === 'select' ? 'select' : 'input');
  input.name = field.FieldCode;
  input.required = Boolean(field.RequiredField);
  if (field.FieldType === 'select') {
    const blank = node('option', 'Select a reason'); blank.value = ''; input.append(blank);
    for (const option of field.options) { const entry = node('option', option.Label); entry.value = option.ValueCode; input.append(entry); }
  } else if (field.FieldType === 'integer') {
    input.type = 'number'; input.step = '1';
    if (field.MinInteger != null) input.min = field.MinInteger;
    if (field.MaxInteger != null) input.max = field.MaxInteger;
  } else if (field.MatchPattern) input.pattern = field.MatchPattern;
  label.append(input);
  return label;
}

async function workflow(id) {
  const target = $('#workflow-content'); target.textContent = 'Loading actions…';
  const result = await request(id ? `workflow?id=${id}` : 'workflow')
    .catch((error) => { target.textContent = 'The requested workflow could not be loaded.'; throw error; });
  target.replaceChildren(node('h2', id ? `Donation ${id} · ${result.state.replaceAll('_', ' ').toLowerCase()}` : 'New donation offer'));
  if (!result.actions.length) target.append(node('p', 'No actions are available for this state and account.'));
  for (const action of result.actions) {
    const form = node('form'); form.className = 'fields'; form.setAttribute('aria-label', action.ActionLabel);
    for (const field of action.fields) form.append(fieldInput(field));
    const submit = node('button', action.ActionLabel); submit.className = 'primary'; form.append(submit);
    let retryPayload = '', retryKey;
    form.addEventListener('submit', run(async () => {
      const data = new FormData(form), fields = {};
      for (const field of action.fields) {
        const value = data.get(field.FieldCode);
        if (value !== '') fields[field.FieldCode] = field.FieldType === 'integer' ? Number(value) : value;
      }
      if (!id) {
        const payload = JSON.stringify(fields);
        if (payload !== retryPayload) {
          retryPayload = payload;
          retryKey = crypto.randomUUID();
        }
        fields._requestKey = retryKey;
      }
      submit.disabled = true;
      try {
        const saved = await request('workflow', {id, action: action.ActionCode, fields});
        $('#workflow-search input').value = saved.DonationID;
        await workflow(saved.DonationID);
        await dashboard();
        notice(`Saved donation ${saved.DonationID}.`);
      } finally { submit.disabled = false; }
    }));
    target.append(form);
  }
}
$('#workflow-search').addEventListener('submit', run((event) => workflow(Number(new FormData(event.currentTarget).get('id')) || null)));
