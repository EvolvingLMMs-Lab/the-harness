import { describe, it } from 'node:test'
import assert from 'node:assert/strict'

globalThis.location = { search: '' }
const { moved, region, resized, under } = await import('./capture.js')

describe('The region of a screenshot', () => {
    const area = { x: 100, y: 100, w: 200, h: 100 }

    it('is the same whichever corner it was drawn from, inside the picture, and not a click', () => {
        assert.deepEqual(region({ x: 300, y: 200, w: -200, h: -100 }, 1000, 800), area)
        assert.deepEqual(region({ x: -50, y: 700, w: 100, h: 300 }, 1000, 800), { x: 0, y: 700, w: 50, h: 100 })
        assert.equal(region({ x: 10, y: 10, w: 2, h: 300 }, 1000, 800), null)
    })

    it('is resized by the edges the handle holds, and turns over past the opposite one', () => {
        assert.deepEqual(resized(area, 'e', 50, 999, 1000, 800), { x: 100, y: 100, w: 250, h: 100 })
        assert.deepEqual(resized(area, 'nw', -20, 10, 1000, 800), { x: 80, y: 110, w: 220, h: 90 })
        assert.deepEqual(resized(area, 'w', 260, 0, 1000, 800), { x: 300, y: 100, w: 60, h: 100 })
        assert.equal(resized(area, 'w', 200, 0, 1000, 800), area)
    })

    it('keeps its size at the edge of the picture when it is moved', () => {
        assert.deepEqual(moved(area, 5000, -5000, 1000, 800), { x: 800, y: 0, w: 200, h: 100 })
    })

    it('is for a click the front window at the point, cut at the screen, else the whole screen', () => {
        const windows = [[-50, 0, 200, 200], [0, 0, 600, 600]]
        assert.deepEqual(under({ x: 20, y: 20 }, windows, 1000, 800), { x: 0, y: 0, w: 150, h: 200 })
        assert.deepEqual(under({ x: 300, y: 20 }, windows, 1000, 800), { x: 0, y: 0, w: 600, h: 600 })
        assert.deepEqual(under({ x: 900, y: 700 }, windows, 1000, 800), { x: 0, y: 0, w: 1000, h: 800 })
    })
})
