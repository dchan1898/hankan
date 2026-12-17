'use strict';
for (const link of document.querySelectorAll('[data-photo]')) {
  link.addEventListener('click', event => {
    event.preventDefault();
    document.querySelector('#photo').src = link.href;
    document.querySelector('#photo').alt = link.querySelector('img').alt;
  });
}
for (const form of document.querySelectorAll('[data-confirm]')) {
  form.addEventListener('submit', event => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
}
for (const select of document.querySelectorAll('select[name=status]')) {
  const date = select.form.elements.paid;
  function switchDate() {
    date.required = select.value === '납부';
    date.disabled = !date.required;
    date.parentElement.hidden = date.disabled;
  }
  select.addEventListener('change', switchDate);
  switchDate();
}
const search = document.querySelector('#search');
const state = document.querySelector('#state');
if (search && state) {
  function filter() {
    const items = [...document.querySelectorAll('[data-name]')];
    for (const item of items) {
      item.hidden = !item.dataset.name.includes(search.value.trim()) ||
        Boolean(state.value && item.dataset.state !== state.value);
    }
    document.querySelector('#no-results').hidden = items.some(item => !item.hidden);
  }
  search.addEventListener('input', filter);
  state.addEventListener('change', filter);
}
document.querySelector('[data-print]')?.addEventListener('click', () => window.print());
document.querySelector('[data-back]')?.addEventListener('click', () => history.back());
window.addEventListener('pageshow', event => {
  if (event.persisted) location.reload();
});
