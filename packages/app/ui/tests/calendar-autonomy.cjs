// Run with Playwright installed and HARNESS_TEST_URL pointing to an isolated test identity.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')
const test = require('node:test')

test('calendar waits for its initial read and serializes autonomous mode writes', async () => {
    const browser = await chromium.launch()
    try {
        const page = await browser.newPage()
        const url = new URL(process.env.HARNESS_TEST_URL)
        url.searchParams.set('view', 'calendar')
        let paused = false
        let releaseRead, releaseSave
        const reading = new Promise(resolve => { releaseRead = resolve })
        const saving = new Promise(resolve => { releaseSave = resolve })
        await page.route('**/api/agent/calendar?**', async route => {
            await reading
            await route.fulfill({ json: { entries: [], paused_own: paused } })
        })
        let writes = 0
        await page.route('**/api/agent/own', async route => {
            writes++
            paused = !route.request().postDataJSON().on
            await saving
            await route.fulfill({ json: { paused_own: paused } })
        })
        await page.goto(url.href)
        const own = page.locator('[data-own]')
        await own.waitFor()
        assert.equal(await own.isDisabled(), true)
        releaseRead()
        await page.waitForSelector('[data-own]:enabled:checked')
        const later = page.locator('[data-later]')
        if (await later.isVisible()) await later.click()
        await own.click()
        assert.equal(await own.isDisabled(), true)
        assert.equal(await own.isChecked(), true)
        await own.evaluate(node => node.click())
        releaseSave()
        await page.waitForSelector('[data-own]:enabled:not(:checked)')
        assert.equal(writes, 1)
    } finally {
        await browser.close()
    }
})
