"""SOP pictures (picture files, pictures in .docx and PDF) go to the model as images; patient text stays redacted."""
import io
import json
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from inclusion_api.roi import EXAMPLE
from model_router import Image, Message, ModelRouter, RouterConfig
from model_router.providers.azure_claude import AzureClaude
from model_router.providers.azure_openai import AzureOpenAI
from model_router.providers.base import ProviderRequest
from router_api.settings import ApiSettings
from test_inclusion import ENDPOINT, KEY, Azure, plain_app

H = {"X-API-Key": KEY}
ROUTE = "/v1/inclusion-exclusion?format=full"

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 20   # 5 KB: big enough to count as content
ICON = b"\x89PNG\r\n\x1a\n" + b"\0" * 200


def docx(text: str, media: dict[str, bytes]) -> bytes:
    body = f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", body)
        for name, data in media.items():
            z.writestr(f"word/media/{name}", data)
    return buf.getvalue()


@pytest.fixture
def azure():
    return Azure()


@pytest.fixture
def client(azure):
    router = ModelRouter(RouterConfig(azure_endpoint=ENDPOINT, azure_api_key="a", max_retries=0),
                         transport=httpx.MockTransport(azure), sleep=lambda s: None)
    with TestClient(plain_app(router, ApiSettings(api_keys=(KEY,)))) as c:
        yield c


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("INCLUSION_API_SOP_DIR", str(tmp_path))
    ehr = tmp_path / "33333333"
    (ehr / "facilities" / "22222227").mkdir(parents=True)
    (ehr / "aliases.txt").write_text("cerner\n")
    (ehr / "request_type.txt").write_text("fhir\n")
    (ehr / "sop.docx").write_bytes(docx("1.1 Open the Documents tab.", {"image1.png": PNG, "image2.png": ICON}))
    (ehr / "facilities" / "22222227" / "tabs.png").write_bytes(PNG)
    return tmp_path


def test_pictures_come_from_docx_and_picture_files(folder):
    from inclusion_api.sop_library import library_images, library_sops
    images = library_images("33333333", "22222227")
    assert [i.title for i in images] == ["33333333/sop.docx: image1.png", "33333333/facilities/22222227/tabs.png"]
    assert all(i.media_type == "image/png" for i in images)   # the 200-byte icon is left out
    assert [d.title for d in library_sops("33333333", "22222227")] == ["33333333/sop.docx"]   # no text doc for a picture
    assert [i.title for i in library_images("33333333", "22222227", limit=1)] == ["33333333/facilities/22222227/tabs.png"]


def test_a_docx_of_screenshots_only_is_kept(folder):
    from inclusion_api.sop_library import library_sops
    (folder / "33333333" / "shots.docx").write_bytes(docx("", {"image1.png": PNG}))
    docs = {d.title: d.content for d in library_sops("33333333")}
    assert "pictures only" in docs["33333333/shots.docx"]


def test_the_model_gets_the_images_with_the_note(client, azure, folder):
    body = {**EXAMPLE, "facility": {"facilityId": "22222227"}}
    patient = client.post(ROUTE, headers=H, json=body).json()["patients"][0]
    assert patient["sopImages"] == ["33333333/sop.docx: image1.png", "33333333/facilities/22222227/tabs.png"]
    user = azure.bodies[0]["messages"][-1]["content"]
    kinds = [p["type"] for p in user]
    assert kinds == ["text", "image_url", "text", "image_url", "text"]
    assert user[0]["text"] == "Reference image: 33333333/sop.docx: image1.png"
    assert user[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "1958-05-18" not in json.dumps(azure.bodies[0])   # the note is still redacted


def test_images_can_be_turned_off(client, azure, folder, monkeypatch):
    monkeypatch.setenv("INCLUSION_API_SOP_IMAGES", "0")
    patient = client.post(ROUTE, headers=H, json=EXAMPLE).json()["patients"][0]
    assert patient["sopImages"] == [] and isinstance(azure.bodies[0]["messages"][-1]["content"], str)


def test_picture_files_can_be_previewed(client, folder):
    r = client.get("/v1/sops/preview", headers=H, params={"path": "33333333/facilities/22222227/tabs.png"})
    assert r.status_code == 200 and r.json()["type"] == "image"


def _request(images):
    return ProviderRequest(model="m", system="Be brief.", documents_block=None,
                           messages=[Message(role="user", content="earlier"), Message(role="assistant", content="ok"),
                                     Message(role="user", content="now")], schema=None, temperature=0, max_tokens=10,
                           images=images, image_turn=2)


def test_both_providers_put_the_images_on_the_user_turn():
    image = Image(title="tab.png", media_type="image/png", data="AAAA")
    cfg = RouterConfig(azure_endpoint="https://res.services.ai.azure.com/")
    _, _, openai = AzureOpenAI().build(_request([image]), cfg)
    assert openai["messages"][1]["content"] == "earlier"
    assert openai["messages"][3]["content"][1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    _, _, claude = AzureClaude().build(_request([image]), cfg)
    assert claude["messages"][2]["content"][1]["source"] == {"type": "base64", "media_type": "image/png", "data": "AAAA"}
    _, _, plain = AzureOpenAI().build(_request([]), cfg)
    assert plain["messages"][-1]["content"] == "now"


def test_pictures_in_a_pdf_are_found(folder):
    pil = pytest.importorskip("PIL.Image")
    from inclusion_api.sop_library import library_images
    scan = pil.new("RGB", (300, 200))
    scan.putdata([((x * 7 + y * 13) % 256,) * 3 for y in range(200) for x in range(300)])
    scan.save(folder / "33333333" / "scanned.pdf")
    titles = [i.title for i in library_images("33333333")]
    assert "33333333/scanned.pdf: page 1 image.jpg" in titles
