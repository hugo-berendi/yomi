const assert = require('node:assert/strict')
const { pathToFileURL } = require('node:url')
const [app, driver, executablePath] = process.argv.slice(2)

async function test(browser) {
  console.log(browser.version())
  const page = await browser.newPage()
  page.setDefaultTimeout(5000)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('console', msg => { if (msg.type() === 'error') console.error(msg.text()) })
  await page.goto(pathToFileURL(app + '/index.html').href)
  const photos = async () => {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    await page.waitForSelector('header img')
    await page.waitForSelector('aside img')
    assert.equal(await page.locator('canvas').count(), 0)
  }
  await photos()
  await page.evaluate(() => window.pet())
  async function loops(red) {
    await page.waitForFunction(red => ['header', 'aside'].map(tag => {
      const canvas = document.querySelector(tag + ' canvas')
      if (!canvas) return false
      const [r, g] = canvas.getContext('2d').getImageData(5, 5, 1, 1).data
      if (r !== red) return false
      if (canvas.row !== r) {
        canvas.row = r
        canvas.frames = []
      }
      if (canvas.frames.at(-1) !== g) canvas.frames.push(g)
      return canvas.frames.length >= 5
    }).every(Boolean), red)
    for (const tag of ['header', 'aside']) {
      const frames = await page.locator(tag + ' canvas').evaluate(c => c.frames)
      console.log(tag, red, frames)
      assert.ok(frames.every((g, i) => g === (i % 2 ? 200 - frames[0] : frames[0])))
      assert.ok([0, 200].includes(frames[0]))
    }
  }
  await loops(50)
  await page.evaluate(() => window.think(true))
  await loops(130)
  await page.evaluate(() => { window.think(false); window.show('default', true) })
  await loops(210)
  await page.evaluate(() => window.pet({ enabled: false }))
  await photos()
  await page.evaluate(() => { window.show('other'); window.pet() })
  await photos()
  await page.evaluate(() => window.show('default', false, 'elsewhere'))
  await photos()
  await page.evaluate(() => { window.show(); window.pet({ slug: 'other' }) })
  await photos()
  await page.evaluate(() => window.pet({ spritesheetBase64: 'broken' }))
  await photos()
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.evaluate(() => window.pet())
  await page.waitForFunction(() => document.querySelectorAll('canvas').length === 2)
  const pixels = () => page.locator('canvas').evaluateAll(nodes =>
    nodes.map(c => [...c.getContext('2d').getImageData(5, 5, 1, 1).data]))
  for (let i = 0; i < 8; i++) {
    await page.waitForTimeout(80)
    assert.deepEqual(await pixels(), [[50, 0, 0, 255], [50, 0, 0, 255]])
  }
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await loops(50)
  assert.deepEqual(errors, [])
}

require(driver).chromium.launch({ executablePath, args: ['--allow-file-access-from-files'] })
  .then(async browser => {
    try { await test(browser) } finally { await browser.close() }
  })
