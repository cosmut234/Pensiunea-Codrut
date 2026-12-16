import io
import json
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sync_site_facts as site
from gazda import remote
from vps import github_sync


class SiteSyncTests(unittest.TestCase):
    def test_singular_price_and_reverting_preserve_unrelated_times(self):
        source = '<p>Camera dublă pornește de la 240 lei pe noapte. Programul este 11:00–15:00.</p>'
        one = site.render(source, 1, 320, "16:30", "10:15", 1)
        self.assertIn("1 leu pe noapte", one)
        self.assertEqual(site.render(one, 240, 320, "15:00", "11:00", 2), source)

    @unittest.skipUnless((site.ROOT / ".git").exists(), "Requires a local Git checkout")
    def test_head_without_private_facts(self):
        names = subprocess.check_output(["git", "ls-tree", "--name-only", "HEAD"], cwd=site.ROOT).decode().splitlines()
        paths = [name for name in names if name in ("img", "fonts", "vendor", "_redirects")
                 or Path(name).suffix in (".html", ".js", ".css", ".txt", ".xml")]
        compressed = subprocess.check_output(["git", "archive", "--prefix=snapshot/", "--format=tar.gz",
                                              "HEAD", "--", *paths], cwd=site.ROOT)
        facts = json.loads((site.ROOT / site.FACTS).read_bytes())
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            remote._extract(io.BytesIO(compressed), root)
            site.check_public(site.sources(root), facts, legacy=True)
            facts["policies"].update(check_in_after="16:30", check_out_by="10:15")
            for nights, d, f in ((1, 260, 520), (3, 520, 260), (2, 310, 310)):
                facts["rooms"]["double"]["from_ron_per_room_night"] = d
                facts["rooms"]["family"]["from_ron_per_room_night"] = f
                facts["whole_property"]["minimum_nights"] = nights
                facts["policies"]["cancellation"] = f"Anunțați gazda cu cel puțin {site.notice(nights)} înainte de sosire."
                changes = site.sync(root, facts, public_only=True)
                self.assertNotIn(site.FACTS, changes)
                self.assertFalse((root / site.FACTS).exists())
                self.assertIn(f"const wholeMinimumNights = {nights};", changes["site.js"])
                self.assertIn("11:00–15:00", changes["family.html"])
                self.assertIn(f"at least {nights} day" + ("s" if nights > 1 else "") + " before arrival", changes["en.html"])
                self.assertIn(f"cel puțin {site.notice(nights)} înainte de data sosirii", changes["intrebari-frecvente.html"])
                self.assertIn(f'content="Tarife de cazare în Moieciu de Jos | De la {min(d, f)} lei', changes["tarife-cazare-moieciu.html"])
                site.check_public(site.sources(root), facts)
            self.assertEqual(site.sync(root, facts, public_only=True), {})

    def test_dialog_and_calculator_in_node(self):
        # Execute the local UI against a small DOM, with no browser, network or installation needed.
        original = (site.ROOT / "site.js").read_text(encoding="utf-8")
        versions = [site.render(original, 271, 356, "16:30", "10:15", n) for n in (1, 2, 3)]
        runner = r"""
const vm = require("node:vm");
const assert = require("node:assert/strict");
const sources = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
class Element {
  addEventListener(name, fn) { this[name] = fn; }
  hasAttribute(name) { return name === "data-booking"; }
  classList = { add() {}, contains() { return false; } };
  dataset = { booking: "whole" };
  closest() { return this; }
}
for (const [i, source] of sources.entries()) for (const lang of ["ro", "en"]) {
  const n = i + 1;
  const arrival = Object.assign(new Element(), { value: "2099-12-31", validity: { valid: true } });
  const departure = Object.assign(new Element(), { value: "2100-01-01", validity: {
    get rangeUnderflow() { return departure.value < departure.min; }
  } });
  const stay = new Element(), whole = {}, hint = {}, total = {};
  const form = Object.assign(new Element(), { elements: { arrival, departure, stay } });
  const fields = { form, "#booking-whole-note": whole, "#booking-date-note": hint, ".booking-close": new Element() };
  const dialog = Object.assign(new Element(), { setAttribute() {}, showModal() {}, querySelector: name => fields[name] });
  const inputs = { "#party": { selectedOptions: [{ dataset: { double: "1", family: "1" } }] },
    "#nights": { value: String(n) }, "output span": {}, "output strong": total };
  const budget = Object.assign(new Element(), { querySelector: name => inputs[name] });
  const document = Object.assign(new Element(), { documentElement: Object.assign(new Element(), { lang }),
    body: { append() {} }, querySelectorAll: () => [], getElementById: () => null,
    querySelector: name => name === "[data-budget]" ? budget : null, createElement: () => dialog });
  const window = Object.assign(new Element(), { HTMLDialogElement: { prototype: { showModal() {} } } });
  vm.runInNewContext(source, { document, window, Element });
  assert.equal(Number(total.textContent.replace(/\D/g, "")), n * (271 + 356));
  document.click({ target: new Element(), button: 0, preventDefault() {} });
  const words = lang === "en" ? (n === 1 ? "night" : "nights") : (n === 1 ? "noapte" : "nopți");
  assert.ok(dialog.innerHTML.includes(n + " " + words + "."));
  assert.equal(whole.hidden, false);
  assert.equal(departure.min, "2100-01-0" + n);
  assert.equal(departure.validity.rangeUnderflow, n > 1);
  assert.equal(!!hint.textContent, n > 1);
  stay.value = "double";
  stay.change();
  assert.equal(whole.hidden, true);
  assert.equal(departure.min, "2100-01-01");
  assert.equal(hint.textContent, "");
}
"""
        subprocess.run(["node", "-e", runner], input=json.dumps(versions).encode(), check=True, timeout=15)

    @patch.object(github_sync, "token", return_value="test")
    @patch.object(github_sync.requests, "get")
    def test_pinned_snapshot(self, get, token):
        # The verifier checks asset existence. Keep the fixture small.
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            files = [*site.ROOT.iterdir(), site.ROOT / site.FACTS]
            for folder in ("img", "fonts", "vendor"):
                files.extend((site.ROOT / folder).rglob("*"))
            for file in files:
                name = file.relative_to(site.ROOT)
                if name.parts[0] in ("img", "fonts", "vendor") and file.is_file():
                    archive.addfile(tarfile.TarInfo("snapshot/" + name.as_posix()))
                elif (name.as_posix() == site.FACTS or
                      len(name.parts) == 1 and (file.suffix in (".html", ".js", ".css", ".xml", ".txt")
                                                or file.name == "_redirects")):
                    archive.add(file, "snapshot/" + name.as_posix())
        stream.seek(0)
        get.return_value.__enter__.return_value.raw = stream
        facts = json.loads((site.ROOT / site.FACTS).read_bytes())
        facts["rooms"]["double"]["from_ron_per_room_night"] = 271
        facts["rooms"]["family"]["from_ron_per_room_night"] = 356
        facts["policies"].update(check_in_after="16:30", check_out_by="10:15")
        facts["whole_property"]["minimum_nights"] = 3
        changes = github_sync.site_changes("base", facts)
        self.assertIn("1.254 lei", changes["tarife-cazare-moieciu.html"])
        self.assertIn("1.424 lei", changes["tarife-cazare-moieciu.html"])
        self.assertIn("4:30 pm", changes["en.html"])
        self.assertIn("10:15 am", changes["en.html"])
        self.assertIn("Minimum 3 nopți", changes["inchiriere-integrala-pensiune-moieciu.html"])
        self.assertIn("11:00–15:00", changes["family.html"])
        self.assertIn("|| 356;", changes["site.js"])
        self.assertEqual(json.loads(changes[site.FACTS])["rooms"]["published_examples_ron"],
                         site.examples(271, 356))
        for name, text in changes.items():
            if name != site.FACTS:
                self.assertEqual(site.render(text, 271, 356, "16:30", "10:15", 3), text, name)
