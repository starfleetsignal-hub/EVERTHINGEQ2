"""Run with:  python3 -m unittest discover -s tools -p "test_*.py"   (needs PyYAML, as convert.py does)."""
import json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import convert, fetch, wiki_sync


def page_md(title, source, body="Body text.\n", kind="page"):
    return (
        "---\n"
        "title: %s\n"
        "type: %s\n"
        "source:\n"
        "  title: %s\n"
        "  url: https://eq2.fandom.com/wiki/%s\n"
        "---\n\n%s" % (json.dumps(title, ensure_ascii=False), kind, source, source.replace(" ", "_"), body)
    )


class WikiSyncApply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.content = os.path.join(self.tmp, "content")
        self.converted = os.path.join(self.tmp, "converted")
        self.raw = os.path.join(self.tmp, "raw")
        os.makedirs(self.raw)
        self._saved = (wiki_sync.CONTENT, convert.CONTENT, convert.RAW, fetch.RAW)
        wiki_sync.CONTENT = self.content
        convert.CONTENT = self.converted
        convert.RAW = self.raw
        fetch.RAW = self.raw

    def tearDown(self):
        wiki_sync.CONTENT, convert.CONTENT, convert.RAW, fetch.RAW = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_existing(self, kind_dir, slug, title, source, body="Old body.\n"):
        d = os.path.join(self.content, kind_dir)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, slug + ".md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(page_md(title, source, body, kind="lore" if kind_dir == "lore" else "page"))
        return path

    def write_raw(self, title, pageid, wikitext, categories=None):
        rec = {"title": title, "pageid": pageid, "revid": 2, "timestamp": "2026-12-21T00:00:00Z",
               "categories": categories or [], "redirects": [], "wikitext": wikitext}
        return fetch.save_raw(rec)

    def convert_raw(self):
        files = sorted(os.path.join(self.raw, n) for n in os.listdir(self.raw) if n.endswith(".json"))
        convert.main(files)

    def test_brell_serilis_infobox_title_updates_existing_file(self):
        """Wiki page Brell Serilis displays as Duke of Below; sync must not look up Duke_of_Below.json."""
        existing = self.write_existing("lore", "brell-serilis", "Duke of Below", "Brell Serilis")
        self.write_raw("Brell Serilis", 11217,
                       "{{DeityInformation|\ntitle = Duke of Below|\nalignment = Neutral|\n}}\nUpdated lore.\n",
                       ["Gods"])
        self.convert_raw()
        self.assertFalse(os.path.exists(os.path.join(self.raw, "Duke_of_Below.json")))
        self.assertTrue(os.path.exists(os.path.join(self.raw, "Brell_Serilis.json")))
        report, written = wiki_sync.apply_converted(wiki_sync.raw_records(), set())
        self.assertEqual(report["updated"], ["Brell Serilis"])
        self.assertEqual(written, [existing])
        text = open(existing, encoding="utf-8").read()
        self.assertIn("Updated lore.", text)  # converted body replaces the old lore page
        self.assertIn("title: Duke of Below", text)
        self.assertTrue(os.path.exists(existing))
        self.assertFalse(os.path.exists(os.path.join(self.content, "lore", "duke-of-below.md")))

    def test_aa_gladiator_display_title_updates_existing_file(self):
        """Infobox title [[Gladiator]] sanitizes to _Gladiator_.json, which fetch never wrote."""
        existing = self.write_existing("pages", "warrior-stamina", "[[Gladiator]]", "Warrior Stamina")
        self.write_raw("Warrior Stamina", 9001,
                       "{{AA2Information|\nclass = Warrior|\ntitle = [[Gladiator]]|\ndesc = Now updated.|\n}}\n")
        self.convert_raw()
        self.assertEqual(fetch.safe_name("[[Gladiator]]"), "_Gladiator_.json")
        self.assertFalse(os.path.exists(os.path.join(self.raw, "_Gladiator_.json")))
        report, written = wiki_sync.apply_converted(wiki_sync.raw_records(), set())
        self.assertEqual(report["updated"], ["Warrior Stamina"])
        self.assertEqual(written, [existing])
        self.assertIn("Now updated.", open(existing, encoding="utf-8").read())
        self.assertTrue(os.path.exists(os.path.join(self.content, "pages", "gladiator.md")) is False)

    def test_overlord_piped_infobox_title_updates_existing_file(self):
        existing = self.write_existing("pages", "defensive-minded", "[[Overlord (Title)|Overlord]]", "Defensive Minded")
        self.write_raw("Defensive Minded", 92230,
                       "{{AA2Information|\nclass = Guardian|\ntitle = [[Overlord (Title)|Overlord]]|\ndesc = Buffed.|\n}}\n")
        self.convert_raw()
        self.assertEqual(fetch.safe_name("[[Overlord (Title)|Overlord]]"), "_Overlord_Title_Overlord_.json")
        report, _ = wiki_sync.apply_converted(wiki_sync.raw_records(), set())
        self.assertEqual(report["updated"], ["Defensive Minded"])
        self.assertIn("Buffed.", open(existing, encoding="utf-8").read())

    def test_does_not_delete_unrelated_page_with_same_display_title(self):
        title_page = self.write_existing("pages", "overlord", "Overlord", "Overlord", "The prefix title.\n")
        aa_page = self.write_existing("pages", "defensive-minded", "Overlord", "Defensive Minded", "Old AA.\n")
        self.write_raw("Defensive Minded", 92230,
                       "{{AA2Information|\nclass = Guardian|\ntitle = Overlord|\ndesc = New AA text.|\n}}\n")
        self.convert_raw()
        wiki_sync.apply_converted(wiki_sync.raw_records(), set())
        self.assertTrue(os.path.exists(title_page))
        self.assertIn("The prefix title.", open(title_page, encoding="utf-8").read())
        self.assertIn("New AA text.", open(aa_page, encoding="utf-8").read())

    def test_new_page_slug_collision_keeps_existing_article(self):
        existing = self.write_existing("pages", "shared-slug", "Shared Slug", "Shared Slug", "Keep me.\n")
        self.write_raw("Shared Slug!", 4242, "A different wiki page that slugifies the same way.\n")
        self.convert_raw()
        report, written = wiki_sync.apply_converted(wiki_sync.raw_records(), set())
        self.assertEqual(report["new"], ["Shared Slug!"])
        dest = os.path.join(self.content, "pages", "shared-slug-4242.md")
        self.assertEqual(written, [dest])
        self.assertTrue(os.path.exists(existing))
        self.assertIn("Keep me.", open(existing, encoding="utf-8").read())
        self.assertIn("different wiki page", open(dest, encoding="utf-8").read())

    def test_remove_deleted_wiki_page_by_source_title(self):
        gone = self.write_existing("lore", "brell-serilis", "Duke of Below", "Brell Serilis")
        keep = self.write_existing("pages", "overlord", "Overlord", "Overlord")
        report, _ = wiki_sync.apply_converted({}, {"Brell Serilis"})
        self.assertEqual(report["removed"], ["Brell Serilis"])
        self.assertFalse(os.path.exists(gone))
        self.assertTrue(os.path.exists(keep))

    def test_fetch_keeps_titles_that_share_a_safe_name(self):
        a = self.write_raw("A/B", 11, "slash page")
        b = self.write_raw("A:B", 22, "colon page")
        self.assertNotEqual(a, b)
        titles = {json.load(open(p, encoding="utf-8"))["title"] for p in (a, b)}
        self.assertEqual(titles, {"A/B", "A:B"})
        records = wiki_sync.raw_records()
        self.assertEqual(set(records), {"A/B", "A:B"})


class FrontMatter(unittest.TestCase):
    def test_reads_quoted_wikilink_display_title(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "p.md")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(page_md("[[Gladiator]]", "Warrior Stamina"))
            self.assertEqual(wiki_sync.front(path), ("[[Gladiator]]", "Warrior Stamina"))
            self.assertEqual(wiki_sync.wiki_title(path), "Warrior Stamina")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
