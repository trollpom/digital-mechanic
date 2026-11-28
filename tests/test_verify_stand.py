"""A renamed or broken web build must be checked before demo API requests."""
import httpx
import pytest
from scripts.verify_stand import verify_frontend


@pytest.mark.parametrize("title", ["MotorMind AI", "Цифровой механик — Проверка автомобиля"])
def test_frontend_accepts_both_project_titles(title):
    html = f'<title>{title}</title><div id="root"></div><script type="module" src="/assets/index-demo.js"></script>'
    paths = []
    def respond(request):
        paths.append(request.url.path)
        return httpx.Response(200, text=html if request.url.path == "/" else "console.log(1)",
                              headers={"Content-Type": "text/html" if request.url.path == "/" else "text/javascript"})
    with httpx.Client(base_url="https://stand.test", transport=httpx.MockTransport(respond)) as client:
        verify_frontend(client)
    assert paths == ["/", "/assets/index-demo.js"]


@pytest.mark.parametrize("failure", ["missing_bundle", "html_bundle", "unrelated_page"])
def test_frontend_rejects_incomplete_builds(failure):
    html = '<title>Цифровой механик</title><div id="root"></div><script src="/assets/index-demo.js"></script>'
    if failure == "unrelated_page":
        html = '<title>Cloudflare</title>'
    def respond(request):
        if request.url.path == "/":
            return httpx.Response(200, text=html, headers={"Content-Type": "text/html"})
        return httpx.Response(404 if failure == "missing_bundle" else 200, text=html,
                              headers={"Content-Type": "text/html"})
    with httpx.Client(base_url="https://stand.test", transport=httpx.MockTransport(respond)) as client:
        with pytest.raises((ValueError, httpx.HTTPStatusError)):
            verify_frontend(client)


@pytest.mark.parametrize("manual,page,slug", [("536.3902150 РЭ",173,"yamz-536-re"),("536.01.02 РК",411,"yamz-536-rk")])
def test_model_verification_accepts_both_verified_factory_books(manual,page,slug):
    from scripts.verify_stand import verify_model_reply
    quote="для выпускных клапанов: 0,40–0,50 мм"
    def respond(request):
        if request.url.path == '/api/chat':
            return httpx.Response(200,json={"mode":"agent","usage":[{}],"text":quote,"sources":[{"manual":manual,"pdf_page":page,"excerpt":quote,"url":f"/api/manuals/{slug}#page={page}"}]})
        assert request.url.path == '/api/manuals/'+slug
        assert request.headers['range']=='bytes=0-7'
        return httpx.Response(206,content=b'%PDF-1.7',headers={'Content-Type':'application/pdf'})
    with httpx.Client(base_url='https://stand.test',transport=httpx.MockTransport(respond)) as client:
        verify_model_reply(client,{'vehicle_id':'O658MX98','session_id':'S-0061'})


@pytest.mark.parametrize("failure",['wrong_manual','wrong_page','unrelated_excerpt'])
def test_model_verification_rejects_unsubstantiated_norm(failure):
    from scripts.verify_stand import verify_model_reply
    quote="для выпускных клапанов: 0,40–0,50 мм"
    source={"manual":"536.01.02 РК","pdf_page":411,"excerpt":quote,"url":"/api/manuals/yamz-536-rk#page=411"}
    if failure=='wrong_manual':source['manual']='236-1000400 РК'
    if failure=='wrong_page':source['pdf_page']=412
    if failure=='unrelated_excerpt':source['excerpt']='Установить крышку головки цилиндров.'
    def respond(request):
        assert request.url.path=='/api/chat'
        return httpx.Response(200,json={"mode":"agent","usage":[{}],"text":quote,"sources":[source]})
    with httpx.Client(base_url='https://stand.test',transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ValueError,match='Норматив не подтверждён'):
            verify_model_reply(client,{'vehicle_id':'O658MX98','session_id':'S-0061'})
