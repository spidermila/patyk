import { it, expect } from 'vitest'
import axios from 'axios'
import router from '@/router'

it('mounts the app into #app', async () => {
  axios.get.mockResolvedValue({ data: [] })
  document.body.innerHTML = '<div id="app"></div>'
  await import('@/main.js')
  await router.isReady()
  expect(document.body.textContent).toContain('The Patyk')
  expect(document.querySelector('form.mac-check')).not.toBeNull()
  expect(axios.get).toHaveBeenCalledWith('/api/acl/interfaces')
})
