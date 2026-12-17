import { beforeEach, vi } from 'vitest'

vi.mock('axios', () => ({ default: { get: vi.fn(), post: vi.fn() } }))
vi.mock('socket.io-client', () => ({
  default: vi.fn(() => ({
    handlers: {},
    on(event, cb) { this.handlers[event] = cb },
    disconnect: vi.fn(),
  })),
}))

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  vi.spyOn(console, 'log').mockImplementation(() => {})
})
Element.prototype.scrollIntoView = vi.fn()
