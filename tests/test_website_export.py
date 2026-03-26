from pathlib import Path
import tempfile
import unittest

from confinia.storage import Storage
from confinia.website_export import export_publications_to_website


class WebsiteExportTests(unittest.TestCase):
    def test_export_publications_bootstraps_missing_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            website_root = root / "Website" / "latex-css"
            (website_root / "articles").mkdir(parents=True)
            (website_root / "content").mkdir(parents=True)
            storage = Storage(root / "state.sqlite")

            manifest = export_publications_to_website(
                storage=storage,
                website_cfg={
                    "enabled": True,
                    "root": str(website_root),
                    "base_url": "https://confinia.xyz",
                    "max_articles": 16,
                },
            )

            self.assertTrue((website_root / "index.html").exists())
            self.assertTrue(manifest["enabled"])
            self.assertEqual(manifest["article_count"], 0)
            storage.close()

    def test_export_publications_writes_generated_articles_and_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            website_root = root / "Website" / "latex-css"
            articles_dir = website_root / "articles"
            content_dir = website_root / "content"
            articles_dir.mkdir(parents=True)
            content_dir.mkdir(parents=True)
            (website_root / "index.html").write_text(
                "<html><body><div id=\"article-tags\"><p>manual</p></div></body></html>",
                encoding="utf-8",
            )
            (articles_dir / "manual-note.html").write_text(
                """<!DOCTYPE html>
<html><head>
<meta property="article:published_time" content="2026-03-01" />
<meta property="article:tag" content="manual" />
</head><body><h2>Manual Note</h2></body></html>
""",
                encoding="utf-8",
            )
            storage = Storage(root / "state.sqlite")
            report_json = root / "process_report.json"
            report_md = root / "process_report.md"
            report_json.write_text("{}", encoding="utf-8")
            report_md.write_text("# report", encoding="utf-8")
            storage.record_process_report(
                run_id="run_1",
                summary="process summary",
                findings=[{
                    "source_role": "chief_strategist",
                    "title": "Public process finding",
                    "finding": "This is strong enough to publish.",
                    "evidence": ["clear process delta"],
                    "recommended_action": "publish_external",
                    "publication_candidate": True,
                }],
                metrics={"publication_candidate_count": 1},
                report_json_path=report_json,
                report_md_path=report_md,
            )
            frontier_json = root / "frontier_report.json"
            frontier_md = root / "frontier_report.md"
            frontier_json.write_text("{}", encoding="utf-8")
            frontier_md.write_text("# frontier", encoding="utf-8")
            storage.record_frontier_report(
                source_run_id="run_1",
                frontier_run_id="frontier_1",
                status="completed",
                trigger_classification="wake",
                summary="frontier summary",
                body_markdown="frontier body",
                proposal_candidates=[],
                candidate_hypotheses=[],
                publication_candidates=[{
                    "title": "Frontier public note",
                    "summary": "A public frontier finding.",
                    "body_markdown": "# Frontier\n\n- New structure.",
                    "publication_target": "external",
                    "tags": ["frontier", "primary"],
                    "evidence": ["non-obvious structure"],
                }],
                indicator_requests=[],
                analysis_requests=[],
                operator_pings=[],
                open_questions=[],
                report_json_path=frontier_json,
                report_md_path=frontier_md,
            )
            manifest = export_publications_to_website(
                storage=storage,
                website_cfg={
                    "enabled": True,
                    "root": str(website_root),
                    "base_url": "https://confinia.xyz",
                    "max_articles": 16,
                },
            )
            self.assertTrue(Path(manifest["articles_js_path"]).exists())
            self.assertTrue(Path(manifest["manifest_path"]).exists())
            articles_js = Path(manifest["articles_js_path"]).read_text(encoding="utf-8")
            self.assertIn("Manual Note", articles_js)
            self.assertIn("Frontier public note", articles_js)
            self.assertIn("Public process finding", articles_js)
            index_text = (website_root / "index.html").read_text(encoding="utf-8")
            self.assertIn("Frontier public note", index_text)
            self.assertIn("Public process finding", index_text)
            sitemap_text = (website_root / "sitemap.xml").read_text(encoding="utf-8")
            self.assertIn("manual-note.html", sitemap_text)
            self.assertIn("confinia-", sitemap_text)
            storage.close()


if __name__ == "__main__":
    unittest.main()
