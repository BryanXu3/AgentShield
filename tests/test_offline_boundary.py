"""Check public static resources and keep the local inference boundary closed."""

from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from test_platform_control import grant, post, read

WEB = Path(__file__).resolve().parents[1] / "web"


class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = set()

    def handle_starttag(self, tag, attrs):
        if tag in {"img", "link", "script", "a"}:
            for name, value in attrs:
                if name in {"src", "href"}:
                    self.references.add(value)


def test_static_pages_reference_only_bundled_resources(product):
    _, client, _ = product
    for page in WEB.glob("*.html"):
        parser = Assets()
        parser.feed(page.read_text())
        for reference in parser.references:
            url = urlsplit(reference)
            if url.netloc:
                assert url.hostname == "127.0.0.1"
                continue
            if not url.path:
                continue
            resource = WEB / url.path.lstrip("/")
            assert resource.is_file(), (page.name, reference)
            if url.path.startswith("../docs/"):
                continue
            response = client.get("/" + url.path.lstrip("/"))
            assert response.status_code == 200, (page.name, reference)
    for path in ("/.env", "/local-accounts.json", "/src/agentshield_lab/platform/api.py"):
        assert client.get(path).status_code == 404


def test_offline_gateway_never_forwards_an_authorized_object_to_a_model(product):
    app, client, _ = product
    delegation = grant(product)
    obj = read(product, delegation).json()["object"]
    result = post(
        client,
        "/model",
        {
            "grant_id": delegation["grant"]["id"],
            "objects": [obj["id"]],
            "prompt": "summarize this synthetic case",
            "model": "qwen3:14b",
        },
        delegation["access_token"],
    )
    assert result.status_code == 503
    assert len(app.state.store.page("alpha", "object")) == 1
