from pathlib import Path

from contentops_publisher.history.dedup import compute_similarity, find_similar_topics
from contentops_publisher.history.store import HistoryStore


def test_similarity_detects_rephrased_title():
    existing = [
        ("Multistage Shaft Seal Maintenance on Twin-Shaft Concrete Mixers", "Editorial Log row 42"),
        ("Selecting Architectural Porcelain Slabs for Commercial Lobbies", "Editorial Log row 43"),
    ]
    matches = find_similar_topics(
        "Guide to Twin-Shaft Concrete Mixer Multistage Shaft Seal Maintenance",
        existing,
        threshold=0.55,
    )
    assert len(matches) == 1
    assert matches[0].score >= 0.65

    unrelated = compute_similarity(
        "High-Density Polyethylene Barrier Bottles for Agricultural Solvents",
        existing[0][0],
    )
    assert unrelated < 0.25


def test_history_store_retains_drafted_cancelled_and_reported(tmp_path: Path):
    store = HistoryStore(db_path=tmp_path / "test_history.db")
    id1 = store.record_article(
        batch_date="14/12/2026",
        site_key="acme_industrial",
        report_site_name="Acme Industrial",
        titles_by_lang={"en": "Drafted Container Specs", "id": "Spesifikasi Wadah Draf"},
        report_title="Drafted Container Specs",
        topic_angle="container-wall-thickness",
        keywords=["hdpe", "container"],
        source_urls=["https://acme-industrial.example.com/en/products"],
        image_url="https://acme-industrial.example.com/images/c1.jpg",
        image_source_page="https://acme-industrial.example.com/en/products",
        author="EDITOR_A",
        status="cancelled",
    )
    store.update_status(id1, status="reported", cms_article_id="501", cms_url="https://acme-industrial.example.com/en/blog/detail/id/501")
    rows = store.list_articles("acme_industrial")
    assert len(rows) == 1
    assert rows[0]["status"] == "reported"
    assert rows[0]["cms_article_id"] == "501"
    assert rows[0]["titles_by_lang"]["en"] == "Drafted Container Specs"
