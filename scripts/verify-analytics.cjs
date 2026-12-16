// node verify-analytics.cjs [public-site-root] with Playwright on NODE_PATH or installed locally.
// External requests are intercepted so these tests never enter production reports.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const { createServer } = require('node:http');
const { readFileSync, existsSync } = require('node:fs');
const { resolve, extname } = require('node:path');
const snapshot = process.argv[2];
const realTag = !snapshot && process.env.ANALYTICS_REAL_TAG === '1';
const originalDialog = snapshot && !readFileSync(resolve(snapshot, 'site.js'), 'utf8').includes('wholeMinimumNights');

const legacyContacts = snapshot && !readFileSync(resolve(snapshot, 'site.js'), 'utf8').includes('const bookingRef =');
const paths = ['/', '/en', '/intrebari-frecvente', '/bucatarie-si-gratar', '/iarna-in-moieciu', '/drum-bucuresti-moieciu', '/gdpr', '/atractii', '/ciubar', '/family', '/moieciuvsbran', '/trasee', '/weekend', '/cazare-moieciu-cu-ciubar', '/cazare-familii-moieciu', '/inchiriere-integrala-pensiune-moieciu', '/tarife-cazare-moieciu'];

async function checkGuideAnalytics(context, base) {
  const page = await context.newPage();
  const exerciseLinks = () => page.evaluate(() => {
    // Click through child elements without leaving the document or opening external sites.
    const article = document.querySelector('.guide-body');
    const click = link => {
      link.addEventListener('click', event => event.preventDefault(), { once: true });
      link.firstElementChild ? link.firstElementChild.click() : link.click();
    };
    for (const href of [
      '/#camere', '/cazare-familii-moieciu?note=PRIVATE_NOTE#PRIVATE_SECTION',
      '/cazare-moieciu-cu-ciubar', '/inchiriere-integrala-pensiune-moieciu',
      '/tarife-cazare-moieciu#buget', '/#contact', '/weekend', 'https://example.org/cazare-familii-moieciu',
    ]) {
      const link = document.createElement('a');
      link.href = href;
      link.innerHTML = '<span>PRIVATE_LABEL</span>';
      article.append(link);
      click(link);
      link.remove();
    }
    click(document.querySelector('footer a[href="/#camere"]'));
    if (location.pathname === '/moieciuvsbran') {
      click(article.querySelector('a[data-guesthouse-map]') ||
        article.querySelector('a[href*="query_place_id=ChIJwTv00os3s0ARm7v3Bo26CHc"]'));
      click(article.querySelector('a[href*="/maps/dir/"]'));
      click(article.querySelector('a[href*="query_place_id=ChIJmVlBL8RHs0ARYKIzlHSwf_4"]'));
    }
    return (window.dataLayer || []).filter(entry => entry[0] === 'event').map(entry => [entry[1], entry[2]]);
  });

  await page.goto(base + '/moieciuvsbran');
  assert.deepEqual(await exerciseLinks(), [], 'Refused guide and map clicks must not be recorded');
  await page.locator('[data-cookie-settings]').click();
  await page.locator('[data-cookie-accept]').click();
  for (const path of ['/moieciuvsbran', '/atractii', '/ciubar', '/family', '/trasee', '/weekend', '/gdpr']) {
    await page.goto(base + path + '?note=PRIVATE_NOTE#PRIVATE_SECTION');
    await page.waitForFunction(() => window.dataLayer?.some(entry => entry[0] === 'config'));
    const fields = { page_path: path, page_language: 'ro' };
    const expected = path === '/gdpr' ? [] : ['rooms', 'family', 'hot_tub', 'whole', 'rates']
      .map(stay_destination => ['guide_to_stay', { ...fields, stay_destination }]);
    if (path === '/moieciuvsbran') {
      expected.push(['click_maps', { ...fields, contact_method: 'maps' }],
        ['guide_map_click', fields], ['guide_map_click', fields]);
    }
    assert.deepEqual(await exerciseLinks(), expected, path + ': only the expected events and safe fields, once per click');
  }
  await page.close();
}

async function checkWinterContacts(context, base) {
  const page = await context.newPage();
  const path = '/iarna-in-moieciu';
  const events = () => page.evaluate(() => (window.dataLayer || [])
    .filter(entry => entry[0] === 'event').map(entry => [entry[1], entry[2]]));
  const clickContacts = () => page.evaluate(() => {
    for (const prefix of ['tel:', 'https://wa.me/', 'https://www.google.com/maps']) {
      const link = document.querySelector(`footer a[href^="${prefix}"]`);
      link.addEventListener('click', event => event.preventDefault(), { once: true });
      link.click();
    }
  });
  const expected = ['phone', 'whatsapp', 'maps'].map(contact_method =>
    ['click_' + contact_method, { page_path: path, page_language: 'ro', contact_method }]);

  // The preceding withdrawal left a saved refusal in this context.
  await page.goto(base + path + '?utm_source=instagram&utm_medium=social&utm_campaign=iarna-2026-2027');
  await clickContacts();
  assert.deepEqual(await events(), [], 'A saved refusal must block winter contact events');
  assert.equal(await page.evaluate(() => Boolean(window.gtag)), false);
  await page.locator('[data-cookie-settings]').click();
  await page.locator('[data-cookie-accept]').click();

  for (const source of ['instagram', 'facebook', 'tiktok']) {
    await page.goto(`${base}${path}?utm_source=${source}&utm_medium=social&utm_campaign=iarna-2026-2027&note=PRIVATE_NOTE#PRIVATE_FRAGMENT`);
    const config = await page.evaluate(() => window.dataLayer.find(entry => entry[0] === 'config')[2]);
    assert.equal(config.campaign_source, source);
    assert.equal(config.campaign_medium, 'social');
    assert.equal(config.campaign_name, 'iarna-2026-2027');
    assert.equal(config.page_location, base + path);
    await clickContacts();
    assert.deepEqual(await events(), expected, source + ': once per contact, safe fields only');
    await page.locator('.mobile-actions [data-booking]').evaluate(link => link.click());
    assert.deepEqual(await events(), [...expected,
      ['availability_open', { page_path: path, page_language: 'ro', contact_method: 'whatsapp' }],
    ], 'Opening the winter availability form is not a WhatsApp click');
    await page.locator('.booking-close').click();
  }

  await page.goto(base + '/gdpr');
  await page.locator('a[href^="mailto:"]').first().evaluate(link => {
    link.addEventListener('click', event => event.preventDefault(), { once: true });
    link.click();
  });
  assert.deepEqual(await events(), [
    ['click_email', { page_path: '/gdpr', page_language: 'ro', contact_method: 'email' }],
  ]);

  await page.locator('[data-cookie-settings]').click();
  await Promise.all([page.waitForNavigation(), page.locator('[data-cookie-reject]').click()]);
  await page.goto(base + path + '?utm_source=tiktok&utm_medium=social&utm_campaign=iarna-2026-2027');
  await clickContacts();
  assert.deepEqual(await events(), [], 'No winter contact events after withdrawal');
  assert.equal(await page.evaluate(() => Boolean(window.gtag)), false);
  await page.close();
}

// Read the public offer independently of the calculator and the booking script.
async function checkPublicOffer(context, base) {
  const page = await context.newPage();
  await page.goto(base + '/inchiriere-integrala-pensiune-moieciu');
  const note = await page.locator('.rate-note').textContent();
  const minimum = Number(note.match(/Minimum ([1-9]\d{0,4}) /)?.[1]);
  assert(minimum && note.includes(`Minimum ${minimum} ${minimum === 1 ? 'noapte' : 'nopți'}.`), 'Missing whole-house minimum');

  await page.goto(base);
  const business = await page.locator('script[type="application/ld+json"]').evaluate(script =>
    JSON.parse(script.textContent)['@graph'].find(node => node['@type'] === 'LodgingBusiness'));
  const rate = room => {
    const offer = business.makesOffer.find(item => item.itemOffered['@id'].endsWith('/#' + room));
    const price = offer.priceSpecification.minPrice;
    assert(Number.isInteger(price) && price >= 1 && price <= 99999, 'Invalid price for ' + room);
    return price;
  };
  const d = rate('double'), f = rate('family');
  const faq = await page.locator('.faq-list').textContent();
  const time = value => {
    assert.match(value, /^(?:[01]\d|2[0-3]):[0-5]\d:00$/);
    const [hour, minutes] = value.split(':').map(Number);
    assert(faq.includes(value.slice(0, 5)));
    return `${hour % 12 || 12}${minutes ? value.slice(2, 5) : ''} ${hour < 12 ? 'am' : 'pm'}`;
  };
  const arrival = time(business.checkinTime), departure = time(business.checkoutTime);
  assert(faq.includes('după ora ' + business.checkinTime.slice(0, 5)));
  assert(faq.includes('până la ora ' + business.checkoutTime.slice(0, 5)));
  const notice = faq.match(/cel puțin (o zi|[1-9]\d{0,4} zile) înainte de sosire/);
  assert(notice, 'Missing cancellation notice');
  const days = notice[1] === 'o zi' ? 1 : parseInt(notice[1], 10);
  await page.goto(base + '/en');
  const english = await page.locator('.faq-list').textContent();
  assert(english.includes('Check in after ' + arrival));
  assert(english.includes('check out by ' + departure));
  assert(english.includes(`at least ${days} ${days === 1 ? 'day' : 'days'} before arrival`));
  await page.locator('#whole [data-booking="whole"]').click();
  const wholeNote = page.locator('#booking-whole-note');
  assert(await wholeNote.isVisible());
  if (originalDialog) assert.equal(minimum, 2);
  assert.equal(await wholeNote.textContent(), originalDialog ? 'Whole guesthouse bookings have a two-night minimum.' :
    `Whole guesthouse bookings require at least ${minimum} ${minimum === 1 ? 'night' : 'nights'}.`);
  await page.close();
  return { d, f, minimum };
}

async function checkRates(context, base, { d, f, minimum }) {
  const page = await context.newPage();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(base + '/tarife-cazare-moieciu?note=PRIVATE_NOTE#PRIVATE_FRAGMENT');
  await page.waitForFunction(() => window.dataLayer?.some(entry => entry[0] === 'config'));
  const party = page.locator('#party');
  const nights = page.locator('#nights');
  const total = page.locator('output strong');
  const nightly = [d, f, f, 2*d, d+f, 2*f, 3*f];
  assert.equal(await party.locator('option').count(), nightly.length);
  assert.equal(await nights.locator('option').count(), 14);
  for (const [index, rate] of nightly.entries()) {
    await party.selectOption({ index });
    for (let n = 1; n <= 14; n++) {
      await nights.selectOption(String(n));
      const amount = n * rate;
      assert.equal(await total.textContent(), `De la ${amount.toLocaleString('ro-RO')} ${amount === 1 ? 'leu' : 'lei'}`,
        `Starting rate for party ${index}, ${n} nights`);
    }
  }

  const request = page.locator('[data-budget-request]');
  const dialog = page.locator('.booking-dialog');
  await party.selectOption({ label: '4 adulți și 2 copii' });
  await nights.selectOption('3');
  await request.click();
  assert.equal(await dialog.locator('[name=adults]').inputValue(), '4');
  assert.equal(await dialog.locator('[name=children]').inputValue(), '2');
  await dialog.locator('[name=arrival]').fill('2099-12-31');
  assert.equal(await dialog.locator('[name=departure]').inputValue(), '2100-01-03');
  const [whatsapp] = await Promise.all([
    page.waitForRequest(req => req.url().startsWith('https://wa.me/40742599860?')),
    dialog.locator('.booking-submit').click(),
  ]);
  const message = new URL(whatsapp.url()).searchParams.get('text');
  if (!legacyContacts) {
    assert.match(message, /\n\(Ref: tarife-cazare-moieciu\)$/);
    assert.equal(message.match(/\(Ref:/g).length, 1);
    assert.doesNotMatch(message, /PRIVATE_/);
  }
  assert.match(message, /prețul total și disponibilitatea/);
  assert.match(message, /Adulți: 4.*Copii: 2.*O cameră dublă și una de familie/s);
  assert.doesNotMatch(message, /\ble[iu]\b/, 'A calculated minimum must never become a quote');
  assert.doesNotMatch(JSON.stringify(await page.evaluate(() => window.dataLayer)), /2099|2100|O cameră dublă/, 'No dates or room choices in analytics');

  await dialog.locator('.booking-close').click();
  await party.selectOption({ label: '2 adulți și 2 copii' });
  await nights.selectOption('1');
  await request.click();
  assert.equal(await dialog.locator('[name=stay]').inputValue(), 'family');
  assert.equal(await dialog.locator('[value=combination]').count(), 0);
  assert.equal(await dialog.locator('[name=departure]').inputValue(), '2100-01-01');
  await dialog.locator('[name=stay]').selectOption('whole');
  assert.equal(await dialog.locator('[name=departure]').evaluate(field => field.validity.rangeUnderflow), minimum > 1);
  await page.close();
}

async function checkGallery(page, photos = page.locator('a[data-gallery-item]'), index = 0) {
  const opener = photos.nth(index);
  const count = await photos.count();
  const viewer = page.locator('[data-gallery-dialog]');
  const full = viewer.locator('[data-dialog-image]');
  assert.equal(await full.getAttribute('src'), null, 'No full image before opening the gallery');
  await opener.click();
  assert(await viewer.isVisible());
  assert.equal(await full.evaluate(img => img.src), await opener.evaluate(link => link.href));
  await full.evaluate(image => image.decode());
  assert.equal(await full.getAttribute('alt'), await opener.locator('img').getAttribute('alt'));
  await page.keyboard.press('ArrowLeft');
  assert.equal(await full.evaluate(img => img.src), await photos.nth((index + count - 1) % count).evaluate(link => link.href));
  await viewer.getByRole('button', { name: 'Fotografia următoare' }).click();
  assert.equal(await viewer.locator('.gallery-controls span').textContent(), `${index + 1} / ${count}`);
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.querySelector('[data-dialog-image]').hasAttribute('src'));
  assert(await opener.evaluate(link => link === document.activeElement));
}

async function checkPostcards(context, base) {
  const page = await context.newPage();
  const recipient = await context.newPage();
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const current = page.locator('[data-postcard][data-side="current"]');
  const share = page.locator('.postcard-share');
  for (const [path, width] of [['/', 320], ['/en', 1280]]) {
    await page.setViewportSize({ width, height: 780 });
    await recipient.setViewportSize({ width, height: 780 });
    await page.goto(base + path);
    assert.equal(await page.locator('.guestbook figure time').count(), 3);
    assert(await share.isVisible());
    const messages = new Set();
    for (let i = 0; i < 6; i++) {
      const link = new URL(await share.getAttribute('href'));
      assert.equal(link.origin + link.pathname, 'https://wa.me/');
      const [message, url] = link.searchParams.get('text').split('\n');
      assert(message && message === await current.getAttribute('data-message'));
      messages.add(message);
      const image = await current.getAttribute('href');
      const route = '/' + image.split('/').pop().replace(/\.webp$/, '');
      assert.equal(url, 'https://pensiuneacodrut.com' + route);
      assert.equal((await recipient.goto(base + route)).status(), 200);
      assert.equal(await recipient.locator('.picture img').getAttribute('src'), image);
      await recipient.locator('.picture img').evaluate(img => img.decode());
      assert(await recipient.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.equal(await recipient.locator('.button--primary').getAttribute('href'), '/#camere');
      assert.equal(await recipient.locator('.back-home').getAttribute('href'), '/');
      assert.equal(await recipient.locator('.english').getAttribute('href'), '/en#rooms');
      await page.locator('.postcard-controls button').last().click();
    }
    assert.equal(messages.size, 6);
    await current.click();
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => document.querySelector('[data-dialog-image]').getAttribute('src') === null);
    assert.equal(await current.getAttribute('href'), await page.locator('[data-postcard]').nth(1).getAttribute('href'));
    assert(new URL(await share.getAttribute('href')).searchParams.get('text').startsWith(await current.getAttribute('data-message')));
  }
  await recipient.close();
  await page.close();
}

async function checkMobileBookingAndGallery(context, base, minimum) {
  const page = await context.newPage();
  await page.setViewportSize({ width: 320, height: 640 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(base);
  const bar = page.locator('.mobile-actions');
  assert(await bar.isHidden(), 'The hero already offers a booking action');
  const menu = page.locator('[data-menu-toggle]');
  await menu.click();
  const mobileMenu = page.locator('[data-mobile-menu]');
  assert(await mobileMenu.isVisible());
  assert.equal(await menu.getAttribute('aria-expanded'), 'true');
  await menu.focus();
  await page.keyboard.press('Shift+Tab');
  assert(await mobileMenu.locator('a[href], button:not([disabled])').last().evaluate(last => last === document.activeElement));
  await page.keyboard.press('Tab');
  assert(await menu.evaluate(button => button === document.activeElement));
  await page.keyboard.press('Escape');
  assert(await mobileMenu.isHidden());
  assert.equal(await menu.getAttribute('aria-expanded'), 'false');
  assert(await menu.evaluate(button => button === document.activeElement));

  for (const id of ['double', 'family', 'whole']) {
    const pictures = page.locator('#' + id + ' .room-gallery a');
    assert.equal(await pictures.count(), 4);
    await checkGallery(page, pictures);
    await checkGallery(page, pictures, 2);
  }
  await checkGallery(page, page.locator('a[data-gallery-item]'), 3);
  await bar.waitFor({ state: 'visible' });

  const quick = page.locator('[data-quick-booking]');
  const booking = page.locator('.booking-dialog');
  await quick.locator('[name=arrival]').fill('2099-12-31');
  assert.equal(await quick.locator('[name=departure]').getAttribute('min'), '2100-01-01');
  await quick.locator('[name=adults]').selectOption('3');
  await quick.locator('[data-booking]').click();
  assert.equal(await booking.locator('[name=arrival]').inputValue(), '2099-12-31');
  assert.equal(await booking.locator('[name=adults]').inputValue(), '3');
  const departure = booking.locator('[name=departure]');
  assert.equal(await departure.inputValue(), '', 'The quick fields remain optional');
  assert(await booking.evaluate(el => el.scrollWidth <= el.clientWidth), 'Dialog fits at 320px');
  assert((await departure.boundingBox()).width > 200, 'A complete date fits in a single column');
  await departure.fill('2100-01-01');
  await booking.locator('[name=stay]').selectOption('whole');
  const earliest = new Date(Date.UTC(2099, 11, 31 + minimum)).toISOString().slice(0, 10);
  assert.equal(await departure.getAttribute('min'), earliest);
  assert.equal(await departure.evaluate(input => input.checkValidity()), minimum === 1);
  const wholeNote = booking.locator('#booking-whole-note');
  assert(await wholeNote.isVisible());
  assert.equal(await wholeNote.textContent(), originalDialog ? 'Pentru pensiunea întreagă, sejurul minim este de două nopți.' :
    `Pentru pensiunea întreagă, sejurul minim este de ${minimum} ${minimum === 1 ? 'noapte' : 'nopți'}.`);
  const hint = booking.locator('#booking-date-note');
  assert.equal(await hint.isVisible(), minimum > 1);
  await departure.fill(earliest);
  assert(await departure.evaluate(input => input.checkValidity()));
  assert(await hint.isHidden());
  await booking.locator('[name=adults]').fill('12');
  await booking.locator('[name=hotTub]').check();
  await page.keyboard.press('Escape');
  await quick.locator('[name=adults]').evaluate(select => select.focus());
  await page.waitForFunction(() => document.querySelector('[data-quick-booking] [name=adults]').value === '12');
  await page.locator('.mobile-actions [data-booking]').click();
  assert.equal(await booking.locator('[name=stay]').inputValue(), 'whole');
  assert.equal(await booking.locator('[name=adults]').inputValue(), '12');
  assert(await booking.locator('[name=hotTub]').isChecked());
  assert.equal(await departure.inputValue(), earliest);
  await page.close();
}

(async () => {
  const root = snapshot ? resolve(snapshot) : resolve(__dirname, '..');
  const server = createServer((req, res) => {
    let path = new URL(req.url, 'http://localhost').pathname;
    if (path === '/') path = '/index.html';
    if (!extname(path)) path += '.html';
    const file = resolve(root, '.' + path);
    if (!file.startsWith(root) || !existsSync(file)) { res.writeHead(404).end(); return; }
    res.setHeader('Content-Type', ({ '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.jpg': 'image/jpeg', '.webp': 'image/webp' })[extname(file)] || 'application/octet-stream');
    res.end(readFileSync(file));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  let browser;
  try {
    browser = await chromium.launch({
      channel: snapshot && process.platform !== 'win32' ? undefined : 'msedge',
      headless: true,
    });
    const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 390, height: 844 } });
    const tagRequests = [];
    const collections = [];
    const errors = [];
    await context.route('**/*', route => {
      const url = route.request().url();
      if (new URL(url).origin === base) return route.continue();
      if (url.startsWith('https://www.googletagmanager.com/gtag/js?')) {
        tagRequests.push(url);
        if (realTag) return route.continue();
        return route.fulfill({ contentType: 'text/javascript', body: '' });
      }
      if (url.includes('google-analytics.com/') && url.includes('collect')) {
        collections.push(url + '&' + (route.request().postData() || ''));
        return route.fulfill({ status: 204, body: '' });
      }
      if (url.startsWith('https://wa.me/')) return route.fulfill({ status: 204 });
      return route.abort();
    });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(base);
    assert.equal(await page.locator('form').count(), 0, 'The site offers direct contact without a form');
    assert.equal(await page.locator('[data-cookie-banner]').count(), 1, 'Visitors must be able to accept or refuse analytics');
    assert.equal(tagRequests.length, 0, 'No Google tag before consent');
    await page.locator('[data-cookie-reject]').click();
    await page.reload();
    assert.equal(tagRequests.length, 0, 'Refusal must survive reload without loading Google');
    assert.equal(await page.locator('[data-cookie-banner]').isVisible(), false);
    const offer = await checkPublicOffer(context, base);
    await checkMobileBookingAndGallery(context, base, offer.minimum);
    await checkPostcards(context, base);
    const heroBooking = page.locator('.hero-actions [data-booking]').first();
    await heroBooking.click();
    await page.keyboard.press('Escape');
    await page.evaluate(() => window.codrutAnalytics.track('click_whatsapp', { contact_method: 'whatsapp' }));
    assert.equal(await page.evaluate(() => window.dataLayer?.filter(entry => entry[0] === 'event').length || 0), 0, 'Refused contact clicks must not be recorded');
    await page.locator('[data-cookie-settings]').click();
    await page.locator('[data-cookie-accept]').click();
    await page.waitForFunction(() => window.dataLayer?.some(entry => entry[0] === 'config'));
    const bookingButton = page.locator('.hero-actions').getByRole('link', { name: 'Verifică disponibilitatea', exact: true });
    const booking = page.getByRole('dialog', { name: 'Verifică disponibilitatea' });
    const contactEvents = () => page.evaluate(() => window.dataLayer.filter(entry => entry[0] === 'event' && entry[1] === 'click_whatsapp').length);
    const initialEvents = await contactEvents();
    await page.locator('.postcard-share').evaluate(link => {
      link.addEventListener('click', event => event.preventDefault(), { once: true });
      link.click();
    });
    assert.equal(await contactEvents(), initialEvents, 'Sharing a postcard is not a reservation request');
    await bookingButton.click({ timeout: 3000 });
    assert(await booking.isVisible());
    const formEvents = () => page.evaluate(() => window.dataLayer
      .filter(entry => entry[0] === 'event' && entry[1].startsWith('availability_'))
      .map(entry => entry[1]));
    await booking.getByRole('button', { name: 'Continuă pe WhatsApp' }).click();
    assert.deepEqual(await formEvents(), ['availability_open'], 'An incomplete form records only its opening');
    assert.equal(await contactEvents(), initialEvents, 'Opening the form is not a WhatsApp contact');
    await page.keyboard.press('Escape');
    assert(await booking.isHidden());
    assert(await bookingButton.evaluate(link => link === document.activeElement));
    await page.locator('.room-card').nth(1).getByRole('link', { name: 'Verifică disponibilitatea' }).click();
    assert.equal(await booking.getByLabel('Tipul de cazare').inputValue(), 'family');
    await booking.getByLabel('Sosire', { exact: true }).fill('2099-07-10');
    await booking.getByLabel('Plecare', { exact: true }).fill('2099-07-10');
    assert.equal(await booking.getByLabel('Plecare', { exact: true }).evaluate(input => input.checkValidity()), false);
    await booking.getByLabel('Plecare', { exact: true }).fill('2099-07-12');
    await booking.getByLabel('Adulți', { exact: true }).fill('2');
    await booking.getByLabel('Copii', { exact: true }).fill('1');
    await booking.getByRole('checkbox', { name: /ciubăr/i }).check();
    const [whatsAppRequest] = await Promise.all([
      page.waitForRequest(request => request.url().startsWith('https://wa.me/40742599860?')),
      booking.getByRole('button', { name: 'Continuă pe WhatsApp' }).click(),
    ]);
    const message = new URL(whatsAppRequest.url()).searchParams.get('text');
    assert(message.includes('Sosire: 10 iulie 2099\nPlecare: 12 iulie 2099'));
    assert.match(message, /Adulți: 2.*Copii: 1/s);
    assert.match(message, /Cameră de familie/);
    assert.match(message, /ciubărul/);
    if (!legacyContacts) assert.match(message, /\n\(Ref: Acasă\)$/);
    assert.equal(await contactEvents(), initialEvents + (legacyContacts ? 1 : 0));
    assert.deepEqual(await formEvents(), ['availability_open', 'availability_open', 'availability_form_complete']);
    assert(!JSON.stringify(await page.evaluate(() => window.dataLayer)).includes('2099'), 'Booking details stay out of Google Analytics');
    assert.equal(tagRequests.length, 1, 'One Google tag after acceptance');
    const commands = await page.evaluate(() => window.dataLayer.map(entry => Array.from(entry)));
    const config = commands.find(entry => entry[0] === 'config');
    assert.equal(config[1], 'G-WFJ6KDGGWN');
    assert.equal(config[2].allow_google_signals, false);
    assert.equal(commands.find(entry => entry[0] === 'consent' && entry[1] === 'default')[2].analytics_storage, 'denied');
    assert.equal(commands.find(entry => entry[0] === 'consent' && entry[1] === 'update')[2].analytics_storage, 'granted');
    if (realTag) {
      await page.waitForFunction(() => window.google_tag_manager, { timeout: 20000 });
      await new Promise((resolve, reject) => {
        const deadline = Date.now() + 15000;
        const check = () => {
          if (collections.some(request => request.includes('en=page_view') && request.includes('tid=G-WFJ6KDGGWN'))) return resolve();
          if (Date.now() > deadline) return reject(new Error('Google tag did not issue a page_view for the supplied ID'));
          setTimeout(check, 100);
        };
        check();
      });
    }
    // Suppress navigation, but dispatch real bubbling clicks to the site's handler.
    await page.evaluate(() => {
      for (const href of ['https://wa.me/40742599860?text=PRIVATE_MESSAGE', 'tel:+40742599860']) {
        const link = document.createElement('a');
        link.href = href; link.textContent = 'PRIVATE_LABEL';
        link.addEventListener('click', event => event.preventDefault());
        document.body.append(link); link.click(); link.remove();
      }
    });
    const events = await page.evaluate(() => window.dataLayer.filter(entry => entry[0] === 'event').map(entry => Array.from(entry)));
    assert.equal(await contactEvents(), initialEvents + (legacyContacts ? 2 : 1), 'Only direct WhatsApp clicks count here');
    assert(events.some(entry => entry[1] === 'click_phone'));
    assert(!JSON.stringify(events).includes('PRIVATE_'), 'Contact text and message URLs must not be sent');
    if (realTag) {
      await new Promise((resolve, reject) => {
        const deadline = Date.now() + 15000;
        const check = () => {
          const expected = ['availability_open', 'availability_form_complete', 'click_whatsapp', 'click_phone'];
          if (expected.every(name => collections.some(request => request.includes(`en=${name}`)))) return resolve();
          if (Date.now() > deadline) return reject(new Error('Google tag did not dispatch the availability and contact events'));
          setTimeout(check, 100);
        };
        check();
      });
    }
    await page.reload();
    await page.waitForFunction(() => window.dataLayer?.some(entry => entry[0] === 'config'));
    assert.equal(tagRequests.length, 2, 'Consent survives reload');
    await context.addCookies([{ name: '_ga', value: 'test', url: base }, { name: '_ga_WFJ6KDGGWN', value: 'test', url: base }]);
    await page.locator('[data-cookie-settings]').click();
    await Promise.all([page.waitForNavigation(), page.locator('[data-cookie-reject]').click()]);
    assert.equal(tagRequests.length, 2, 'Withdrawal must unload and block Google');
    assert(!(await context.cookies()).some(cookie => cookie.name.startsWith('_ga')), 'Withdrawal deletes analytics cookies');
    for (const path of paths) {
      await page.goto(base + path);
      assert.equal(await page.locator('[data-cookie-settings]').count(), 1, `Settings available on ${path}`);
      assert.equal(await page.locator('form').count(), 0, `Direct contact without a form on ${path}`);
      if (!legacyContacts) {
        const link = await page.locator('.mobile-actions a[href^="https://wa.me/"]').first().getAttribute('href');
        const text = new URL(link).searchParams.get('text');
        assert(text.endsWith('(Ref: ' + (path.slice(1) || 'Acasă') + ')'), path);
        assert.equal(text.match(/\(Ref:/g).length, 1);
      }
      assert.equal(await page.locator('.mobile-actions a[href^="https://wa.me/40742599860"]').count(), 1, `Mobile WhatsApp opens directly on ${path}`);
      assert.equal(await page.locator('.mobile-actions a[href="tel:+40742599860"]').count(), 1, `Mobile telephone opens directly on ${path}`);
      if (await page.locator('body.commercial-page').count()) await checkGallery(page);
      if (await page.locator('body.article-page, body.guide-page, body.commercial-page').count()) {
        assert.equal(await page.locator('[data-header]').evaluate(header => header.classList.contains('is-scrolled')), true, `Solid header at the top of ${path}`);
      }
    }
    await page.goto(base + '/en');
    await page.locator('[data-cookie-settings]').click();
    assert.equal(await page.locator('[data-cookie-accept]').innerText(), 'Accept');
    for (const width of [320, 390, 1440]) {
      await page.setViewportSize({ width, height: 844 });
      const baselineWidth = await page.evaluate(() => {
        const banner = document.querySelector('[data-cookie-banner]');
        banner.hidden = true;
        const width = document.documentElement.scrollWidth;
        banner.hidden = false;
        return width;
      });
      if (!snapshot && process.env.ANALYTICS_SCREENSHOTS) {
        await page.screenshot({ path: resolve(process.env.ANALYTICS_SCREENSHOTS, `analytics-${width}.png`) });
      }
      assert(await page.evaluate(baseline => document.documentElement.scrollWidth <= baseline, baselineWidth), `Banner must not add overflow at ${width}px`);
      const box = await page.locator('[data-cookie-banner]').boundingBox();
      assert(box.x >= 0 && box.x + box.width <= width && box.y >= 0 && box.y + box.height <= 844);
    }
    assert.deepEqual(errors, []);
    assert.equal(tagRequests.length, 2, 'Declined pages never load Google');
    await page.evaluate(() => {
      localStorage.setItem('codrut.analytics-consent.v1', JSON.stringify({ value: 'granted', expires: 1 }));
      document.cookie = 'codrut_analytics_consent=; Max-Age=0; Path=/; SameSite=Lax';
    });
    await page.reload();
    assert.equal(await page.locator('[data-cookie-banner]').isVisible(), true, 'Expired consent must ask again');
    assert.equal(tagRequests.length, 2, 'Expired consent cannot load Google');
    await page.addInitScript(() => {
      const nativeSetItem = Storage.prototype.setItem;
      Storage.prototype.setItem = function (key, value) {
        if (window.__blockStorageWrites) throw new Error('Storage unavailable');
        return nativeSetItem.call(this, key, value);
      };
      window.__blockStorageWrites = true;
    });
    await page.reload();
    await page.locator('[data-cookie-accept]').click();
    await page.waitForFunction(() => window.dataLayer?.some(entry => entry[0] === 'config'));
    assert.equal(tagRequests.length, 3, 'Consent works for this page when persistence is unavailable');
    await page.reload();
    assert.equal(await page.locator('[data-cookie-banner]').isVisible(), false, 'The essential preference cookie preserves consent when local storage is unavailable');
    assert.equal(tagRequests.length, 4);
    // Simulate a previously saved grant followed by a browser that can no
    // longer write the preference while the visitor withdraws consent.
    await page.evaluate(() => {
      window.__blockStorageWrites = false;
      localStorage.setItem('codrut.analytics-consent.v1', JSON.stringify({ value: 'granted', expires: Date.now() + 60_000 }));
      window.__blockStorageWrites = true;
    });
    await page.reload();
    await page.waitForFunction(() => window.dataLayer?.some(entry => entry[0] === 'config'));
    assert.equal(tagRequests.length, 5, 'Stored consent enables analytics before withdrawal');
    await page.locator('[data-cookie-settings]').click();
    await Promise.all([page.waitForNavigation(), page.locator('[data-cookie-reject]').click()]);
    assert.equal(tagRequests.length, 5, 'A stale granted preference must not load Google after withdrawal');
    assert.equal((await context.cookies()).find(cookie => cookie.name === 'codrut_analytics_consent')?.value, 'denied', 'Withdrawal is saved in the essential preference cookie');
    assert.equal(await page.locator('[data-cookie-banner]').isVisible(), false, 'Saved refusal keeps the banner closed');
    await checkWinterContacts(context, base);
    await checkGuideAnalytics(context, base);
    await checkRates(context, base, offer);
    const noJsContext = await browser.newContext({ javaScriptEnabled: false, viewport: { width: 390, height: 844 } });
    await noJsContext.route('**/*', route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
    const noJsPage = await noJsContext.newPage();
    for (const path of paths) {
      await noJsPage.goto(base + path);
      assert.equal(await noJsPage.locator('.mobile-actions a[href^="https://wa.me/40742599860"]').isVisible(), true, `WhatsApp remains available without JavaScript on ${path}`);
      assert.equal(await noJsPage.locator('.mobile-actions a[href="tel:+40742599860"]').isVisible(), true, `Telephone remains available without JavaScript on ${path}`);
    }
    assert.equal(await noJsPage.locator('.rate-table').isVisible(), true);
    assert.equal(await noJsPage.locator('[data-budget]').isVisible(), false);
    await noJsContext.close();
    console.log('Analytics verified: consent, refusal, reload, withdrawal, cookies, guide links, maps, direct contact events, rate calculator, ' + paths.length + ' pages, RO/EN, mobile/desktop and contact without JavaScript.');
    if (realTag) console.log(`Real Google tag verified; ${collections.length} collection requests intercepted, none sent to reports.`);
    await context.close();
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => server.close(resolve));
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
