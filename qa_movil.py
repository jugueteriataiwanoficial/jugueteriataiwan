# -*- coding: utf-8 -*-
"""QA + E2E de MOVILES — pagina en blanco e imagenes sin cargar.

Reproduce los modos de fallo reales que deja la pagina muda en algunos
celulares y verifica que la tienda siga usable (y vendiendo) en todos:

  F1  Storage bloqueado  — iOS "Bloquear todas las cookies", modo privado
      antiguo y WebViews sin almacenamiento lanzan SecurityError al tocar
      localStorage/sessionStorage. Antes esas lecturas (carrito, timer y
      atribucion) estaban SIN try/catch en nivel superior: mataban TODO el
      script principal y la tienda quedaba en blanco (grid sin pintar).
      Aqui se bloquea el storage de raiz y se exige: grid pintado, fotos
      cargadas, carrito en memoria y pedido WhatsApp generado.
  F2  Carrito corrupto   — un JSON roto guardado en taiwanCart lanzaba
      SyntaxError en la misma linea nivel superior (misma pagina en blanco).
      Ahora nace vacio y la tienda arranca igual.
  F3  Fotos rotas        — foto inexistente o falla de red: NINGUNA imagen
      puede quedar en blanco/rota; todas caen al placeholder del peluche
      (incluidas las que fallan antes de que el script principal cargue,
      cuando el guard temprano aun es un no-op: las rescata
      barrerImagenesRotas()).
  F4  Red lenta (3G)     — con el catalogo grande bloqueando el parseo a
      mitad del body, se verifica que la pagina PINTA (header + hero) antes
      de que catalogo.js termine: nunca pantalla en blanco total mientras
      llega el catalogo, y el grid termina renderizando.
  F5  Movil real         — emulacion iPhone (Chromium) y motor WebKit
      (el mismo de Safari en iPhone): grid, fotos cargadas, lightbox en
      pantalla y sin desbordes.

Sirve un servidor HTTP local (paridad con GitHub Pages) en 127.0.0.1:8931.

Ejecucion:  python qa_movil.py
"""
import asyncio
import threading
import time
import urllib.parse
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler

from playwright.async_api import async_playwright

PUERTO = 8931
URL = f"http://127.0.0.1:{PUERTO}/index.html"
ERRORES = []
RESULTADOS = []


def ok(fase, etiqueta, cond, extra=""):
    estado = "OK " if cond else "FAIL"
    RESULTADOS.append(f"F{fase}: [{estado}] {etiqueta}" + (f" ({extra})" if extra else ""))
    print(f"  [{estado}] {etiqueta}" + (f" ({extra})" if extra else ""))


def anotar_error(prefijo, e):
    msg = f"{prefijo} {str(e)[:180]}"
    if msg not in ERRORES:
        ERRORES.append(msg)


# Script que inyecta bloqueo total de almacenamiento (init script): cualquier
# acceso a window.localStorage / window.sessionStorage lanza SecurityError,
# exactamente como iOS Safari con "Bloquear todas las cookies".
BLOQUEO_STORAGE = """
(() => {
    const bloquear = (nombre) => {
        try {
            Object.defineProperty(window, nombre, {
                configurable: true,
                get() { throw new DOMException('Access is denied for this document.', 'SecurityError'); },
                set(v) { throw new DOMException('Access is denied for this document.', 'SecurityError'); },
            });
        } catch (e) {}
    };
    bloquear('localStorage');
    bloquear('sessionStorage');
})();
"""

# Semilla de carrito corrupto (JSON roto) en localStorage real.
CARRITO_CORRUPTO = """
(() => {
    try { localStorage.setItem('taiwanCart', '{"producto": {"id": "0123", "qua'); } catch (e) {}
})();
"""


def iniciar_servidor():
    handler = partial(SimpleHTTPRequestHandler, directory=".")
    httpd = HTTPServer(("127.0.0.1", PUERTO), handler)
    httpd.daemon_threads = True
    hilo = threading.Thread(target=httpd.serve_forever, daemon=True)
    hilo.start()
    return httpd


async def esperar_grid(page, tarjetas=60, ms_total=60000):
    """Espera activa a que el grid pinte sus tarjetas (catalogo parseado)."""
    t0 = time.time()
    n = 0
    while (time.time() - t0) * 1000 < ms_total:
        n = await page.evaluate("() => document.querySelectorAll('#productsGrid .product-card').length")
        if n >= tarjetas:
            return True, round(time.time() - t0, 1)
        await page.wait_for_timeout(400)
    return False, round(time.time() - t0, 1)


async def fotos_cargadas(page, minimo):
    """Cuenta fotos del grid realmente decodificadas (o placeholder)."""
    return await page.evaluate("""(minimo) => {
        const imgs = [...document.querySelectorAll('#productsGrid .card-gallery img')];
        const cargadas = imgs.filter(im => im.complete && im.naturalWidth > 0).length;
        return { total: imgs.length, cargadas };
    }""", minimo)


async def pedido_whatsapp(page):
    """Flujo de compra completo: agrega, abre checkout y captura el enlace."""
    await page.evaluate("""() => {
        const p = products.find(x => x.price >= 5000 && x.price <= 60000);
        window.__prodNombre = p.name;
        quickAddDefault(p.id);
    }""")
    await page.wait_for_timeout(600)
    contador = await page.evaluate("() => (document.getElementById('cartCount') || {}).textContent")
    await page.evaluate("() => openOrderForm()")
    await page.wait_for_timeout(800)
    abre = await page.evaluate("() => document.getElementById('orderModal').classList.contains('show')")
    await page.fill("#customerFullName", "Movil QA Sin Storage")
    await page.fill("#customerPhone", "3101234567")
    await page.fill("#customerEmail", "qa@prueba.com")
    await page.select_option("#customerDepartment", label="Valle del Cauca")
    await page.fill("#customerCity", "Cali")
    await page.fill("#customerNeighborhood", "Barrio Centro")
    await page.fill("#customerAddress", "Calle 45 # 23-15")
    await page.wait_for_timeout(600)
    await page.evaluate("""() => {
        const t = document.querySelector('.payment-method-toggle [type=radio], .payment-method-toggle button, .payment-method-toggle label');
        if (t) t.click();
    }""")
    await page.wait_for_timeout(600)
    await page.evaluate("""() => {
        window.__captura = null;
        window.open = (u) => { window.__captura = u; return null; };
    }""")
    await page.evaluate("() => document.getElementById('whatsappBtn').click()")
    await page.wait_for_timeout(1200)
    enlace = await page.evaluate("() => window.__captura")
    nombre = await page.evaluate("() => window.__prodNombre || ''")
    return contador, abre, enlace, nombre


async def main():
    httpd = iniciar_servidor()
    print(f"Servidor local en {URL}")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()

        # ============ FASE 1: STORAGE BLOQUEADO ============
        print("== FASE 1: STORAGE BLOQUEADO (iOS bloqueo de cookies) ==")
        ctx = await browser.new_context(viewport={"width": 390, "height": 844},
                                        is_mobile=True, has_touch=True)
        await ctx.add_init_script(BLOQUEO_STORAGE)
        page = await ctx.new_page()
        page.on("pageerror", partial(anotar_error, "F1:"))
        t0 = time.time()
        await page.goto(URL, wait_until="domcontentloaded", timeout=90000)
        listo, seg = await esperar_grid(page)
        dt = time.time() - t0
        ok(1, f"la tienda PINTA el grid sin storage ({seg}s)", listo, f"{dt:.1f}s totales")

        s = await page.evaluate("""() => ({
            cards: document.querySelectorAll('#productsGrid .product-card').length,
            base: (typeof CATALOGO_BASE !== 'undefined') ? CATALOGO_BASE.length : 0,
            visibles: (typeof products !== 'undefined') ? products.length : 0,
            carritoArray: Array.isArray(cart),
        })""")
        # El inventario cambia todos los dias (cron 4x/dia): el umbral es
        # relativo a lo que trajo catalogo.js, nunca una cifra fija.
        ok(1, "catalogo cargado (inventario del dia)", s["base"] > 1000, str(s["base"]))
        ok(1, "catalogo visible tras las reglas de la tienda",
           s["visibles"] > 500 and s["visibles"] <= s["base"], str(s["visibles"]))
        ok(1, "carrito nace como arreglo (no crash)", s["carritoArray"])

        # el grid pinta tarjetas CON foto real (no en blanco)
        fotos = await fotos_cargadas(page, 10)
        ok(1, "fotos del grid decodifican sin storage",
           fotos["total"] >= 10 and fotos["cargadas"] >= min(10, fotos["total"] // 2),
           f"{fotos['cargadas']}/{fotos['total']}")

        # el cliente PUEDE COMPRAR: carrito en memoria + pedido WhatsApp
        contador, abre, enlace, nombre = await pedido_whatsapp(page)
        ok(1, "agregar al carrito funciona (en memoria)", contador == "1", contador)
        ok(1, "checkout abre sin storage", abre)
        ok(1, "pedido WhatsApp generado sin storage", bool(enlace and "wa.me" in enlace),
           (enlace or "")[:60])
        if enlace:
            texto = urllib.parse.unquote_plus(enlace.split("text=")[1] if "text=" in enlace else "")
            ok(1, "el pedido lleva el producto", nombre[:14].lower() in texto.lower())
            ok(1, "el pedido lleva los datos del cliente", "Calle 45 # 23-15" in texto)
        await page.screenshot(path="QA_screenshots/qa_movil_f1_storage_bloqueado.png")
        await ctx.close()

        # ============ FASE 2: CARRITO CORRUPTO ============
        print("== FASE 2: CARRITO CORRUPTO EN LOCALSTORAGE ==")
        ctx2 = await browser.new_context(viewport={"width": 390, "height": 844})
        await ctx2.add_init_script(CARRITO_CORRUPTO)
        page2 = await ctx2.new_page()
        page2.on("pageerror", partial(anotar_error, "F2:"))
        await page2.goto(URL, wait_until="domcontentloaded", timeout=90000)
        listo2, seg2 = await esperar_grid(page2)
        ok(2, f"pagina vive con carrito corrupto ({seg2}s)", listo2)
        s2 = await page2.evaluate("""() => ({
            n: cart.length,
            contador: (document.getElementById('cartCount') || {}).textContent,
        })""")
        ok(2, "carrito corrupto se descarta (nace vacio)", s2["n"] == 0, str(s2))
        ok(2, "contador de carrito en cero", s2["contador"] in ("0", 0, ""), str(s2["contador"]))
        # y el carrito vuelve a funcionar: agregar no rompe nada
        await page2.evaluate("""() => {
            const p = products.find(x => x.price >= 5000 && x.price <= 60000);
            quickAddDefault(p.id);
        }""")
        await page2.wait_for_timeout(600)
        s2b = await page2.evaluate("() => cart.length")
        ok(2, "carrito vuelve a agregar tras el descarte", s2b == 1, str(s2b))
        await ctx2.close()

        # ============ FASE 3: FOTOS ROTAS -> PLACEHOLDER ============
        print("== FASE 3: FOTOS ROTAS -> PLACEHOLDER (nunca en blanco) ==")
        ctx3 = await browser.new_context(viewport={"width": 390, "height": 844})
        await ctx3.route("**/assets/fotos/**", lambda route: asyncio.ensure_future(route.abort()))
        page3 = await ctx3.new_page()
        page3.on("pageerror", partial(anotar_error, "F3:"))
        await page3.goto(URL, wait_until="domcontentloaded", timeout=90000)
        await page3.wait_for_timeout(4000)
        # Todas las <img> del grid + estaticas caen al placeholder del peluche
        estado = await page3.evaluate("""() => {
            const todas = [...document.querySelectorAll('#productsGrid .card-gallery img, .testimonial-image-container img, #heroProductoImg')];
            const conSrc = todas.filter(im => im.getAttribute('src'));
            const placeholder = conSrc.filter(im => im.src.startsWith('data:image/svg'));
            const rotas = conSrc.filter(im => !im.src.startsWith('data:image/svg') && im.complete && im.naturalWidth === 0);
            const slide = document.querySelector('.card-slide[style*="--img"]');
            return { total: todas.length, conSrc: conSrc.length, placeholder: placeholder.length, rotas: rotas.length,
                     fondoPlaceholder: slide ? slide.style.getPropertyValue('--img').includes('data:image/svg') : null };
        }""")
        ok(3, "todas las fotos caen al placeholder", estado["conSrc"] > 0 and estado["placeholder"] == estado["conSrc"],
           f"{estado['placeholder']}/{estado['conSrc']}")
        ok(3, "ninguna imagen queda rota/en blanco", estado["rotas"] == 0, str(estado["rotas"]))
        ok(3, "el fondo difuso del marco tambien se rescata", estado["fondoPlaceholder"] is True)
        await page3.screenshot(path="QA_screenshots/qa_movil_f3_fotos_placeholder.png")
        await ctx3.close()

        # ============ FASE 4: RED LENTA (3G) ============
        print("== FASE 4: RED LENTA — PINTADO PROGRESIVO SIN PAGINA EN BLANCO ==")
        ctx4 = await browser.new_context(viewport={"width": 390, "height": 844})
        page4 = await ctx4.new_page()
        page4.on("pageerror", partial(anotar_error, "F4:"))
        cdp = await ctx4.new_cdp_session(page4)
        await cdp.send("Network.enable")
        await cdp.send("Network.emulateNetworkConditions", {
            "offline": False,
            "latency": 150,
            "downloadThroughput": int(1.6 * 1024 * 1024 / 8),  # ~1.6 Mbps (3G decente)
            "uploadThroughput": int(750 * 1024 / 8),
        })
        await page4.goto(URL, wait_until="commit", timeout=120000)
        # Observar la ventana de carga: el hero (HTML estatico, arriba del
        # script bloqueante) debe aparecer ANTES de las tarjetas del grid.
        hero_en_dom = False
        vio_hero_sin_grid = False
        t0 = time.time()
        while (time.time() - t0) < 150:
            est = await page4.evaluate("""() => ({
                hero: !!document.getElementById('heroProductoImg'),
                cards: document.querySelectorAll('#productsGrid .product-card').length,
            })""")
            if est["hero"]:
                hero_en_dom = True
                if est["cards"] == 0:
                    vio_hero_sin_grid = True
                    break
            await page4.wait_for_timeout(200)
        ok(4, "el header y el hero pintan ANTES del grid (sin blanco total)",
           hero_en_dom and vio_hero_sin_grid)
        listo4, seg4 = await esperar_grid(page4, ms_total=150000)
        ok(4, f"el grid termina renderizando en red lenta ({seg4}s)", listo4, seg4)
        tiempos = await page4.evaluate("""() => {
            const paint = performance.getEntriesByType('paint').find(e => e.name === 'first-contentful-paint');
            const cat = performance.getEntriesByType('resource').find(e => /catalogo\\.js$/.test(e.name));
            return { fcp: paint ? Math.round(paint.startTime) : null, catalogo: cat ? Math.round(cat.responseEnd) : null };
        }""")
        ok(4, "primer pintado ocurre antes de que llegue catalogo.js",
           tiempos["fcp"] is not None and tiempos["catalogo"] is not None and tiempos["fcp"] < tiempos["catalogo"],
           f"FCP {tiempos['fcp']}ms < catalogo {tiempos['catalogo']}ms")
        await page4.screenshot(path="QA_screenshots/qa_movil_f4_red_lenta.png")
        await ctx4.close()

        # ============ FASE 5: MOVIL REAL (Chromium iPhone + WebKit) ============
        print("== FASE 5: MOVIL REAL — IPHONE (Chromium) ==")
        iphone = await browser.new_context(
            viewport={"width": 390, "height": 844}, device_scale_factor=3, is_mobile=True,
            has_touch=True, user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
        p5 = await iphone.new_page()
        p5.on("pageerror", partial(anotar_error, "F5:"))
        await p5.goto(URL, wait_until="domcontentloaded", timeout=90000)
        listo5, seg5 = await esperar_grid(p5)
        ok(5, f"iphone: grid renderiza ({seg5}s)", listo5)
        fotos5 = await fotos_cargadas(p5, 10)
        ok(5, "iphone: fotos del grid cargan", fotos5["cargadas"] >= min(10, fotos5["total"] // 2),
           f"{fotos5['cargadas']}/{fotos5['total']}")
        desborde = await p5.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        ok(5, "iphone: sin desborde horizontal", desborde <= 3, f"{desborde}px")
        # lightbox con la foto en pantalla (nadie toca una foto que no ve)
        esperando = False
        for _ in range(40):
            esperando = await p5.evaluate(
                "() => { const im = document.querySelector('#productsGrid .card-gallery img'); return !!(im && im.complete && im.naturalWidth > 0); }")
            if esperando:
                break
            await p5.wait_for_timeout(500)
        await p5.evaluate("() => document.getElementById('productos').scrollIntoView()")
        await p5.wait_for_timeout(900)
        await p5.evaluate("""() => {
            const ss = [...document.querySelectorAll('.card-gallery[id^="gal-"] .card-slide')];
            const v = ss.find(el => el.getBoundingClientRect().width > 100) || ss[0];
            if (v) v.click();
        }""")
        await p5.wait_for_timeout(1500)
        lb = await p5.evaluate("""() => {
            const img = document.getElementById('lightboxImage');
            const r = img.getBoundingClientRect();
            return { show: document.getElementById('imageLightbox').classList.contains('show'),
                     visible: r.width > 50, enPantalla: r.x >= 0 && r.x + r.width <= 391 };
        }""")
        ok(5, "iphone: lightbox con foto en pantalla", lb["show"] and lb["visible"] and lb["enPantalla"], str(lb))
        await p5.screenshot(path="QA_screenshots/qa_movil_f5_iphone.png")
        await iphone.close()

        # motor WebKit (el mismo de Safari en iPhone) — se cierra Chromium
        # primero para no competir por conexiones (leccion de qa_e2e F5)
        try:
            await browser.close()
        except Exception:
            pass
        print("== FASE 5b: MOVIL REAL — WEBKIT (motor Safari) ==")
        try:
            wkb = await pw.webkit.launch()
            wk = await wkb.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            wk.on("pageerror", partial(anotar_error, "F5b:"))
            await wk.goto(URL, wait_until="domcontentloaded", timeout=120000)
            listo5b, seg5b = await esperar_grid(wk, ms_total=90000)
            ok(5, f"webkit movil: grid renderiza ({seg5b}s)", listo5b)
            fotos5b = await fotos_cargadas(wk, 10)
            ok(5, "webkit movil: fotos del grid cargan", fotos5b["cargadas"] >= min(10, fotos5b["total"] // 2),
               f"{fotos5b['cargadas']}/{fotos5b['total']}")
            desborde5b = await wk.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            ok(5, "webkit movil: sin desborde horizontal", desborde5b <= 3, f"{desborde5b}px")
            await wk.screenshot(path="QA_screenshots/qa_movil_f5b_webkit.png")
            await wkb.close()
        except Exception as e:
            ok(5, "motor WebKit disponible (runner inestable en Windows)", False, str(e)[:80])

        # ============ RESUMEN ============
        try:
            httpd.shutdown()
        except Exception:
            pass
    fallos = [r for r in RESULTADOS if "[FAIL]" in r]
    print(f"\n== RESUMEN: {len(RESULTADOS)} pruebas | OK: {len(RESULTADOS)-len(fallos)} | FAIL: {len(fallos)} ==")
    for r in fallos:
        print("  " + r)
    print("errores JS:", ERRORES if ERRORES else "(ninguno)")
    with open("reportes/qa_movil_resultado.txt", "w", encoding="utf-8") as fh:
        fh.write("\n".join(RESULTADOS))
        fh.write(f"\n\nErrores JS: {ERRORES or '(ninguno)'}\n")


asyncio.run(main())
