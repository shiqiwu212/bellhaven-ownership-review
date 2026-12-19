const search = document.querySelector('#search')
search.addEventListener('input', () => {
  const query = search.value.trim().toLowerCase()
  let n = 0
  document.querySelectorAll('article').forEach(row => {
    row.hidden = !row.textContent.toLowerCase().includes(query)
    if (!row.hidden) n++
  })
  document.getElementById('count').textContent = n
  document.querySelector('.empty').hidden = n > 0
})
const form = document.querySelector('form')
if (form) form.addEventListener('submit', () => {
  form.querySelector('button').disabled = true
  form.querySelector('button').textContent = 'Reading…'
})
