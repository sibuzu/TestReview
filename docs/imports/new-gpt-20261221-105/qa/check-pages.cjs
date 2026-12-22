const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(process.env.QA_ROOT || path.join(__dirname, '../../../..'));
const { chromium } = require(require.resolve('playwright', {
  paths: [path.join(root, '.cache/qa-tools/node_modules'), '/home/jack/ai/Chemery/node_modules'],
}));
const {installTestSession} = require(path.join(root, 'site/scripts/test-session.cjs'));
const [base, output, ...ids] = process.argv.slice(2);
const parent = 'q-1627';
const alias = 'q-1628';
const widths = [1440, 1120, 390];
const groupIds = [parent, alias];
const normalize = value => value.replace(/\s/gu, '');
const close = (a, b) => Math.abs(a - b) < 1;
const data = JSON.parse(fs.readFileSync(path.join(root, 'site/dist/data.json')));
const baseUrl = new URL(base);

function requireText(element, expected, label) {
  return element.textContent().then(actual => assert.equal(normalize(actual), normalize(expected), label));
}

async function imagesReady(scope) {
  await scope.locator('img').evaluateAll(images => Promise.all(images.map(image => {
    image.loading = 'eager';
    return image.decode();
  })));
}

async function checkComic(comic, spec, published, width) {
  await comic.scrollIntoViewIfNeeded();
  await imagesReady(comic);
  const expected = published.panels.map(panel => panel.image).concat(published.fourth.image);
  const result = await comic.evaluate(section => {
    const words = JSON.parse(section.dataset.protectedWords || '[]');
    const protectedBreaks = [];
    for (const element of section.querySelectorAll('.comic-text')) {
      const lines = [...element.querySelectorAll('.comic-line')].map(line => line.textContent);
      const text = lines.join('');
      let offset = 0;
      const ends = lines.slice(0, -1).map(line => (offset += line.length));
      for (const word of words) {
        for (let start = text.indexOf(word); start >= 0; start = text.indexOf(word, start + word.length)) {
          if (ends.some(end => start < end && end < start + word.length)) protectedBreaks.push(word);
        }
      }
    }
    return {
      docOverflow: document.documentElement.scrollWidth > innerWidth,
      wrapErrors: section.querySelectorAll('[data-wrap-error]').length,
      overflow: [...section.querySelectorAll('.comic-line')]
        .filter(line => line.scrollWidth > line.clientWidth + 1).map(line => line.textContent),
      protectedBreaks,
      autoRows: getComputedStyle(section.querySelector('.comic-grid')).gridAutoRows,
      cells: [...section.querySelectorAll('.comic-cell')].map(cell => cell.getBoundingClientRect().toJSON()),
      artImages: [...section.querySelectorAll('.comic-art img')].map(img => ({
        src: img.getAttribute('src'), alt: img.alt, loaded: img.complete && img.naturalWidth > 0,
        width: img.naturalWidth, height: img.naturalHeight,
        single: img.parentElement.classList.contains('comic-art-single'),
        paintedWidth: img.getBoundingClientRect().width,
        boxWidth: img.parentElement.getBoundingClientRect().width,
        fit: getComputedStyle(img).objectFit,
      })),
    };
  });
  assert.equal(result.docOverflow, false);
  assert.equal(result.wrapErrors, 0);
  assert.deepEqual(result.overflow, []);
  assert.deepEqual(result.protectedBreaks, []);
  assert.equal(result.autoRows, 'auto');
  assert.equal(result.cells.length, 4);
  const [one, two, three, four] = result.cells;
  if (width === 1440) {
    assert.ok(close(one.top, two.top) && close(three.top, four.top) && three.top > one.top);
    assert.ok(close(one.height, two.height) && close(three.height, four.height));
    assert.ok(close(one.width, two.width) && close(one.width, three.width) && close(one.width, four.width));
  }
  if (width === 390) {
    assert.ok(one.top < two.top && two.top < three.top && three.top < four.top);
    assert.ok([two,three,four].every(cell => close(cell.x, one.x) && close(cell.width, one.width)));
  }
  assert.equal(new Set(expected).size, 4);
  assert.deepEqual(result.artImages.map(i => i.src), expected);
  assert.deepEqual(result.artImages.map(i => i.alt), spec.panels.map(p => p.alt).concat(spec.fourth.alt));
  assert.ok(result.artImages.every(i => i.loaded && i.single && i.src.startsWith('assets/comics/')
    && i.paintedWidth <= 180.5 && close(i.paintedWidth, i.boxWidth) && i.fit === 'contain'));
  const panels = comic.locator('.comic-copy');
  for (const [index, panel] of spec.panels.entries()) {
    await requireText(panels.nth(index).locator('h4'), panel.heading, 'heading retained');
    await requireText(panels.nth(index).locator('p'), panel.text, 'copy retained');
  }
  await requireText(comic.locator('.comic-answer'), spec.fourth.answer, 'recap answer retained');
  assert.deepEqual((await comic.locator('.comic-recap li').allTextContents()).map(normalize),
    spec.fourth.points.map(normalize), 'all recap points retained');
  assert.deepEqual((await comic.locator('.comic-caption').allTextContents()).map(normalize),
    spec.panels.filter(p => p.caption).map(p => normalize(p.caption)));
  return result;
}

async function checkView(browser, id, standalone, width) {
  const context = await browser.newContext({viewport: {width, height: 1000}, isMobile: width === 390,
    hasTouch: width === 390, deviceScaleFactor: 1, serviceWorkers: 'block'});
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('response', response => {
    if (response.url().startsWith(base) && response.status() >= 400) errors.push(response.url() + ' ' + response.status());
  });
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    return url.origin === baseUrl.origin && !url.pathname.startsWith('/.netlify/functions/')
      ? route.continue() : route.abort();
  });
  await installTestSession(page);
  try {
    const grouped = groupIds.includes(id);
    const canonical = grouped ? parent : id;
    const row = data.questions.find(q => q.id === canonical);
    const original = grouped ? row.groupQuestions.find(q => q.id === id) : row;
    const url = new URL(standalone ? canonical + '.html' : 'index.html#question/' + id, base);
    await page.goto(url.href);
    const controls = page.locator(standalone ? 'details.review summary' : '#answer-toggle');
    const details = page.locator(standalone ? '.review-content' : '#answer-panel');
    await controls.waitFor();
    assert.equal(await details.isVisible(), false, 'answer starts collapsed');
    const title = page.locator(standalone ? 'main h1' : '#detail h1');
    await requireText(title, row.title, 'canonical page title');
    assert.equal(await page.locator('.review-request').count(), 0, 'resolved review must stay closed');
    if (grouped) {
      assert.deepEqual(await page.locator('[data-group-question]').evaluateAll(
        nodes => nodes.map(el => el.dataset.groupQuestion)), groupIds);
      assert.equal(await page.locator('.reading-passage').count(), 1, 'group common passage once');
      assert.equal(await page.locator('img[src$="gpt105-q-1627-figure.jpg"]').count(), 1, 'common figure once');
      assert.equal(await page.locator('[data-group-question="q-1628"] img[src$="gpt105-q-1628-choices.jpg"]').isVisible(), true);
      const childTitle = await page.locator('[data-group-question="q-1628"] h2').textContent();
      assert.ok(!childTitle.includes('先不變再下降'), 'pre-answer heading discloses the solution');
    }
    const question = grouped
      ? page.locator(`[data-group-question="${id}"] ${standalone ? '.question' : '.detail-question'}`)
      : page.locator(standalone ? '.question' : '.detail-question');
    await requireText(question, original.question, 'original stem and textual choices retained');
    const specificMaterials = grouped ? page.locator('[data-group-question]') : page.locator(standalone ? 'main .content' : '#detail .detail-content');
    for (const table of original.tables || []) {
      assert.ok((await specificMaterials.locator('table caption').allTextContents()).includes(table.caption));
    }
    const scope = grouped ? details.locator(`[data-group-answer="${id}"]`) : details;
    const comic = scope.locator('.native-comic');
    assert.equal(await comic.isVisible(), false);
    assert.equal(await scope.locator(standalone ? '.evidence' : '.modal-source-images').isVisible(), false);
    await controls.click();
    await details.waitFor();
    await page.evaluate(() => document.fonts.ready);
    const paper = scope.locator(standalone ? '.evidence' : '.modal-source-images');
    await imagesReady(paper);
    assert.deepEqual(await paper.locator('img').evaluateAll(img => img.map(i => i.getAttribute('src'))), original.images);
    assert.ok((await scope.locator(standalone ? '.answer' : ':scope > h3').first().textContent()).includes(original.answer));
    const evidence = {id, standalone, viewport: width};
    if (original.teachingComic) {
      const spec = JSON.parse(fs.readFileSync(path.join(root, 'docs/comics', id + '.json')));
      Object.assign(evidence, await checkComic(comic, spec, original.teachingComic, width));
      const screenshot = path.join(output, `${id}-${standalone ? 'standalone' : 'app'}-${width}.png`);
      const screenshotHeight = Math.max(1000, Math.ceil((await comic.boundingBox()).height) + 320);
      await page.setViewportSize({width, height: screenshotHeight});
      await comic.evaluate(section => window.scrollBy(0, section.getBoundingClientRect().top - 140));
      await comic.screenshot({path: screenshot});
      await page.setViewportSize({width, height: 1000});
      Object.assign(evidence, {screenshot, screenshotViewportHeight: screenshotHeight});
    } else {
      assert.equal(await comic.count(), 0);
    }
    if (grouped) {
      const total = row.groupQuestions.filter(child => child.teachingComic).length * 4;
      assert.equal(await details.locator('.native-comic img').count(), total, 'four images for each published child');
      assert.deepEqual(await details.locator('[data-group-answer]').evaluateAll(
        nodes => nodes.map(el => el.dataset.groupAnswer)), groupIds);
    }
    await controls.click();
    assert.equal(await details.isVisible(), false, 'answer and art re-collapse together');
    if (id === alias && !standalone) {
      await page.goto(new URL(alias + '.html', base).href);
      await page.waitForURL('**/index.html#question/' + parent);
      await page.locator('[data-group-question="' + alias + '"]').waitFor();
    }
    assert.deepEqual(errors, []);
    return evidence;
  } finally {
    await context.close();
  }
}

(async () => {
  assert.ok(ids.length && ids.every(id => /^q-16(19|2[0-8])$/.test(id)));
  fs.mkdirSync(output, {recursive: true});
  const browser = await chromium.launch();
  try {
    for (const id of ids) {
      const checks = widths.flatMap(width => [false, true].map(standalone => [standalone, width]));
      const results = await Promise.all(checks.map(([standalone, width]) => checkView(browser, id, standalone, width)
        .catch(error => { throw new Error(`${id}, ${standalone ? 'standalone' : 'app'}, ${width}px: ${error.message}`, {cause: error}); })));
      fs.writeFileSync(path.join(output, id + '-validation.json'), JSON.stringify({
        checkedAt: new Date().toISOString(), revision: data.revision, results,
      }, null, 2) + '\n');
      console.log(id, results.length, 'closed/open/reclosed view checks passed');
    }
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
