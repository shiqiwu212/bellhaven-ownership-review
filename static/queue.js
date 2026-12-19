const find = id => document.getElementById(id)
function filterRows() {
  const q = find('lookup').value.toLowerCase().trim()
  document.querySelectorAll('.choice').forEach(row => {
    row.hidden = !row.innerText.toLowerCase().includes(q) && !row.textContent.toLowerCase().includes(q)
  })
}
function showHistory(history) {
  find('openlist').hidden = history
  find('pastlist').hidden = !history
  find('todo').setAttribute('aria-pressed', String(!history))
  find('past').setAttribute('aria-pressed', String(history))
  find('lookup').value = ''
  filterRows()
}
find('todo').onclick = () => showHistory(false)
find('past').onclick = () => showHistory(true)
find('lookup').oninput = filterRows
// Finishing a note with Enter must not implicitly reject a proposal.
document.querySelector('.decide input[name="reason"]')?.addEventListener('keydown', event => {
  if (event.key === 'Enter') event.preventDefault()
})
const selected = document.querySelector('.current')
if (selected) {
  const pane = document.querySelector('.panes')
  pane.scrollTop = Math.max(0, selected.offsetTop - pane.clientHeight / 3)
}
document.querySelectorAll('form').forEach(form => {
  form.addEventListener('submit', event => {
    const btn = event.submitter
    if (form.classList.contains('decide') && !btn) {
      event.preventDefault()
      return
    }
    if (form.getAttribute('aria-busy') === 'true') {
      event.preventDefault()
      return
    }
    form.setAttribute('aria-busy','true')
    if (btn) btn.textContent = btn.value === 'approve' ? 'Verifying…' : 'Working…'
  })
})
