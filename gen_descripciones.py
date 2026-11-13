#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_descripciones.py — Produce las descripciones de campana de Dropi
leyendo la FOTO real de cada producto con un modelo de vision (API
de NVIDIA NIM, compatible OpenAI; llave en la variable de entorno
NVIDIA_API_KEY). El resultado va a data/descripciones_dropi.json
en TEXTO PLANO (la tienda decidio no usar HTML en Dropi), y
gen_dropi.py lo une al Excel de carga masiva (lo que ya exista ahi
NUNCA se pisa: las correcciones de la duena mandan).

MODO --titulos (fase B): con la misma foto propone el TITULO de
venta con keywords de busqueda (Producto + Marca + Categoria +
Variante) y lo guarda en data/titulos_productos.json. Es el
archivo que canal_ml.py usa para el titulo de las altas y el modo
--titulos; lo que ya exista NUNCA se pisa (la duena corrige y
gana).

MODO --ml (fase C): descripciones de Mercado Libre orientadas al
COMPRADOR FINAL (nunca a revendedores ni dropshippers) y las
guarda en data/descripciones_ml.json. Los candidatos salen del
hub (las 3 categorias del alcance ML); canal_ml.py los consume
con prioridad sobre el copy de Dropi y los publica en altas y en
--descripciones. Lo que ya exista NUNCA se pisa.

Flujo por producto:
  1. Toma los elegibles del Excel Dropi (o del hub en modo --ml).
  2. Salta los que ya tienen descripcion en el JSON.
  3. Descarga la foto original de POSGold (fulls[0] del catalogo).
  4. Le pide al modelo de vision el copy (molde de la tienda: gancho
     con emoji, valor de venta y caracteristicas; solo hechos de la
     foto o del nombre, sin inventar).
  5. Normaliza el HTML, lo valida y lo guarda incrementalmente.

Uso:
    python gen_descripciones.py                  # lote de 20 (top stock primero)
    python gen_descripciones.py --limit 100      # lote mas grande
    python gen_descripciones.py --sku 7020251238901   # un solo producto
    python gen_descripciones.py --titulos        # fase B: titulos con keywords
    python gen_descripciones.py --ml             # fase C: descripciones de ML
    python gen_descripciones.py --modelo nvidia/nemotron-3.5-super-vl-120b-a12b
    python gen_descripciones.py --pausa 3        # mas lento (limites de la API)
"""

import argparse
import base64
import concurrent.futures
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request

import openpyxl

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE_DIR, "hub"))
import mejorar_titulo as mt  # noqa: E402  fase A: entrada generica vs curada
RUTA_CATALOGO = os.path.join(BASE_DIR, "catalogo.js")
RUTA_CARGA = os.path.join(BASE_DIR, "DROPI", "carga-masiva-productos-con-variables.xlsx")
RUTA_JSON = os.path.join(BASE_DIR, "data", "descripciones_dropi.json")
RUTA_TITULOS = os.path.join(BASE_DIR, "data", "titulos_productos.json")
RUTA_ML = os.path.join(BASE_DIR, "data", "descripciones_ml.json")
RUTA_CANAL_ML = os.path.join(BASE_DIR, "data", "canal_ml.json")
RUTA_HUB = os.path.join(BASE_DIR, "hub", "productos.json")
API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODELO_DEFECTO = "nvidia/nemotron-3.5-super-vl-120b-a12b"
MAX_TOKENS = 4000
MIN_CARACTERES, MAX_CARACTERES = 250, 1500
MIN_ML, MAX_ML = 350, 1500
CATEGORIAS_ML = {"jugueteria", "juego-de-mesa", "didactico"}
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

# palabras prohibidas en el copy de ML: el lector es el comprador
# final; hablarle de reventa espanta y contamina la publicacion
PROHIBIDAS_ML = ("revendedor", "revendedores", "revender", "revenda",
                 "dropshipper", "dropshippers", "dropshipping", "dropship",
                 "mayorista", "mayoristas", "3106988465")
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

PROMPT = """Escribe la descripción de un producto para una tienda online de juguetes en Cali, Colombia. La publicación la leen revendedores que necesitan conocer bien el producto antes de comprarlo para revenderlo.

Producto: {nombre} (categoría: {categoria}). La imagen adjunta es la foto real del producto.

Requisitos:
- Español de Colombia con tildes, tuteo, tono cálido y comercial.
- Empieza con un emoji que combine con el producto.
- TEXTO PLANO: sin HTML, sin markdown (nada de ** ni #). Usa saltos de línea para separar párrafos y el carácter "•" para las viñetas.
- Estructura: (1) párrafo gancho con emoji y el nombre del producto; (2) párrafo corto de uso y público ideal; (3) línea "Características:" y debajo 4 o 5 viñetas, cada una en su propia línea empezando con "• ".
- CRÍTICO — no inventes: NO incluyas medidas, pesos, capacidades, edades recomendadas, número de jugadores ni materiales SALVO que se vean claramente en la foto o estén escritos en el nombre del producto. Describe lo que ves (colores, formas, presentación, empaque) y el uso del juguete.
- Sin datos de contacto, sin nombre de tienda, sin notas al final.
- Entre 400 y 700 caracteres. Responde SOLO con el texto."""

PROMPT_TITULO = """Escribe el TÍTULO de venta (para Mercado Libre) de este producto de juguetería. La imagen adjunta es la foto real del producto.

El nombre crudo de la factura del proveedor es: "{nombre}" (categoría: {categoria}).

Requisitos:
- Español de Colombia, con tildes correctas, de 30 a 60 caracteres, una sola línea, sin punto final.
- Estructura: [qué es el producto] [marca o personaje si la foto lo muestra o el nombre lo dice] [estilo o material SOLO si se ve claramente] [cantidad si se ve claramente, por ejemplo "x12" o "pack 6"].
- Usa las palabras exactas que buscaría quien lo quiere comprar (rompecabezas, canicas, trompo, estuche, memorama, yoyo...).
- CRÍTICO — no inventes: NADA de medidas, edades, jugadores, materiales ni capacidades que NO se vean claramente en la foto o estén escritos en el nombre. Si no estás seguro, omite ese dato.
- Capitalización natural: primera letra y nombres propios en mayúscula, el resto en minúscula (nada de TODO EN MAYÚSCULAS).
- Sin emojis, sin símbolos (!, #, ~, *), sin la palabra "juguetería" y sin nombres de tiendas.
- Responde SOLO con el título."""

PROMPT_ML = """Escribe la descripción de un producto para la publicación de Mercado Libre de una juguetería de Cali, Colombia. El lector es el COMPRADOR FINAL: alguien que busca un juguete para su hijo, un regalo o un momento en familia. NUNCA le hables de revendedores, dropshippers, mayoristas, inventario para negocio ni exhibición en punto de venta.

Producto: {nombre} (categoría: {categoria}). La imagen adjunta es la foto real del producto.

Requisitos:
- Español de Colombia con tildes, tuteo, tono cálido y cercano.
- TEXTO PLANO: sin HTML, sin markdown (nada de ** ni #). Usa saltos de línea para separar párrafos y el carácter "•" para las viñetas.
- Estructura: (1) párrafo gancho con el nombre del producto y para qué lo disfruta quien lo compra; (2) párrafo corto sobre el momento de uso (regalo, cumpleaños, tarde de juegos en familia); (3) línea "Características:" y debajo 4 o 5 viñetas, cada una en su propia línea empezando con "• ".
- CRÍTICO — no inventes: NO incluyas medidas, pesos, edades recomendadas, número de jugadores, materiales ni piezas SALVO que se vean claramente en la foto o estén escritos en el nombre del producto. Describe lo que ves (colores, formas, presentación, empaque) y el uso del juguete.
- No menciones tiendas, marcas de la tienda, datos de contacto, WhatsApp, envíos ni garantías: de eso se encarga la publicación.
- Sin emojis.
- Entre 450 y 900 caracteres. Responde SOLO con el texto."""


def log(msg):
    print(msg, flush=True)


def leer_llave():
    key = (os.environ.get("NVIDIA_API_KEY")
           or os.environ.get("VISION_API_KEY") or "")
    if not key:
        log("ERROR: falta la llave. Define la variable de entorno NVIDIA_API_KEY "
            "(o VISION_API_KEY). Nunca va al repo.")
        sys.exit(1)
    return key


def parsear_catalogo():
    h = open(RUTA_CATALOGO, encoding="utf-8").read()
    ini = h.find("const CATALOGO_BASE")
    fin = h.find("];", ini)
    if ini < 0 or fin < 0:
        log("ERROR: catalogo.js sin CATALOGO_BASE")
        sys.exit(1)
    origen = (re.search(r'url:"(https://[^/"]+)', h[ini:fin]) or [None, ""])[1]
    prod = {}
    for trozo in h[ini:fin].split('{id:"')[1:]:
        def c(p):
            m = re.search(p, trozo)
            return m.group(1) if m else ""
        sku = c(r'sku:"(.*?)"').strip()
        if not sku:
            continue
        mf = re.search(r'fulls:\["(.*?)"', trozo)
        mi = re.search(r'image:"(.*?)"', trozo)
        mc = re.search(r'category:"(.*?)"', trozo)
        prod[sku] = {
            "nombre": c(r'name:"(.*?)"'),
            "categoria": mc.group(1) if mc else "",
            "foto": (mf.group(1) if mf else "") or (mi.group(1) if mi else ""),
            "es_full": bool(mf),
            "origen": origen or "https://saldosjugueteriataiwan.com",
        }
    if len(prod) < 100:
        log(f"ERROR: catalogo parseo muy poco ({len(prod)})")
        sys.exit(1)
    return prod


def leer_excel():
    if not os.path.exists(RUTA_CARGA):
        log(f"ERROR: no existe {RUTA_CARGA}; corre gen_dropi.py primero")
        sys.exit(1)
    wb = openpyxl.load_workbook(RUTA_CARGA, read_only=True)
    ws = wb[wb.sheetnames[0]]
    filas = ws.iter_rows(values_only=True)
    next(filas)
    datos = []
    for f in filas:
        sku = str(f[7] or "").strip()
        if sku:
            datos.append({"sku": sku, "nombre": str(f[0] or "").strip(),
                          "categoria": str(f[4] or "").strip(), "stock": int(f[9] or 0)})
    wb.close()
    if not datos:
        log("ERROR: el Excel Dropi no tiene filas legibles")
        sys.exit(1)
    return datos


def candidatos_ml():
    """Candidatos de la fase C: TODO el alcance de ML desde el hub
    (las 3 categorias, con foto), vivos (vendibles) o ya publicados
    en el canal. Excluye ignorados y publicaciones externas."""
    if not os.path.exists(RUTA_HUB):
        log("ERROR: falta hub/productos.json; corre construir_hub.py")
        sys.exit(1)
    with open(RUTA_HUB, encoding="utf-8") as f:
        hub = json.load(f)
    canal = {}
    if os.path.exists(RUTA_CANAL_ML):
        try:
            with open(RUTA_CANAL_ML, encoding="utf-8") as f:
                canal = json.load(f)
        except Exception:
            canal = {}
    ignorados = set(canal.get("ignorados") or [])
    listings = {s for s, l in (canal.get("listings") or {}).items()
                if l.get("origen") != "externo"}
    datos = []
    for p in hub.get("productos", []):
        sku = (p.get("sku") or "").strip()
        if not sku or sku in ignorados:
            continue
        if (p.get("categoria_web") or "").lower() not in CATEGORIAS_ML:
            continue
        if not (p.get("vendible") or sku in listings):
            continue
        if not p.get("fotos"):
            continue
        datos.append({"sku": sku,
                      "nombre": p.get("nombre") or "",
                      "categoria": p.get("categoria_web") or "",
                      "stock": int(p.get("stock") or 0),
                      "foto": p["fotos"][0]})
    if not datos:
        log("ERROR: el hub no trae candidatos ML (revisa construir_hub.py)")
        sys.exit(1)
    return datos


def cargar_json(ruta=RUTA_JSON):
    if os.path.exists(ruta):
        try:
            with open(ruta, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception as e:
            log(f"ERROR: {ruta} corrupto ({e}); revisalo antes de continuar")
            sys.exit(1)
    return {}


def guardar_json(datos, ruta=RUTA_JSON):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
        f.write("\n")


def descargar_foto(url, sku):
    rq = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(rq, timeout=45, context=SSL_CTX) as r:
        return r.read()


def limpiar_texto(texto):
    t = texto.strip()
    t = re.sub(r"^```(?:html)?\s*|\s*```$", "", t)
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    t = re.sub(r"</p>\s*<p[^>]*>", "\n\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = re.sub(r"\*\*\s*(.+?)\s*\*\*", r"\1", t)
    t = re.sub(r"^#+\s*", "", t, flags=re.MULTILINE)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    lineas = [ln.strip() for ln in t.split("\n")]
    return "\n".join(lineas).strip()


def pedir_copy(llave, modelo, prompt, nombre, categoria, foto_bytes, intentos=3):
    b64 = base64.b64encode(foto_bytes).decode()
    cuerpo = {
        "model": modelo,
        "messages": [{"role": "user", "content": [
            {"type": "image_url",
             "image_url": {"url": "data:image/jpeg;base64," + b64}},
            {"type": "text", "text": prompt.format(nombre=nombre, categoria=categoria)},
        ]}],
        "max_tokens": MAX_TOKENS,
        "temperature": 0.3,
    }
    for intento in range(intentos):
        rq = urllib.request.Request(
            API_URL, data=json.dumps(cuerpo).encode(),
            headers={"Authorization": "Bearer " + llave,
                     "Content-Type": "application/json",
                     "Accept": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(rq, timeout=300, context=SSL_CTX) as r:
                resp = json.loads(r.read().decode())
            contenido = (resp["choices"][0]["message"].get("content") or "").strip()
            if not contenido:
                raise ValueError("respuesta sin contenido")
            return limpiar_texto(contenido)
        except urllib.error.HTTPError as e:
            if e.code == 429 and intento < intentos - 1:
                time.sleep(15 * (intento + 1))
                continue
            raise
        except Exception:
            if intento < intentos - 1:
                time.sleep(5 * (intento + 1))
                continue
            raise
    return None


def validar(texto, nombre):
    if not texto or not (MIN_CARACTERES <= len(texto) <= MAX_CARACTERES):
        return False
    if "<" in texto or "**" in texto:
        return False
    if "•" not in texto:
        return False
    prohibidos = ["3106988465", "jugueteria taiwan", "juguetería taiwan"]
    if any(p in texto.lower() for p in prohibidos):
        return False
    return True


def limpiar_titulo(texto):
    t = (texto or "").strip()
    t = re.sub(r"^```(?:text|html)?\s*|\s*```$", "", t)
    t = re.sub(r"\s+", " ", t).strip(" .!?\"'")
    return t


def validar_titulo(titulo):
    t = (titulo or "").strip()
    if not (25 <= len(t) <= 60):
        return False
    if "\n" in t:
        return False
    if re.search(r"[!#\*\[\]{}/<>_~|@]", t):
        return False
    prohibidos = ["jugueteria", "juguetería", "tienda", "3106988465",
                  "https", "www."]
    if any(p in t.lower() for p in prohibidos):
        return False
    # nada de TODO EN MAYUSCULAS (mas de la mitad de las letras)
    letras = [c for c in t if c.isalpha()]
    if letras and sum(1 for c in letras if c.isupper()) > len(letras) / 2:
        return False
    return True


def pedido_mejorable(sku, nombre, guardadas, deterministico=None):
    """En modo --titulos: la vision puede MEJORAR una entrada solo si es
    exactamente el titulo generico de la fase A (la prueba de que ningun
    humano la toco). Un titulo de la duena o de una vuelta previa no se
    pisa."""
    if sku not in guardadas:
        return True
    generica = deterministico or mt.limpiar_nombre(nombre)
    return guardadas[sku] == generica


def validar_ml(texto):
    """Copy ML: largo comodo, viñetas, texto plano y CERO lenguaje de
    reventa (el lector es el comprador final)."""
    t = (texto or "").strip()
    if not (MIN_ML <= len(t) <= MAX_ML):
        return False
    if "<" in t or "**" in t:
        return False
    if "•" not in t:
        return False
    bajo = t.lower()
    if any(p in bajo for p in PROHIBIDAS_ML):
        return False
    return True


def main():
    ap = argparse.ArgumentParser(description="Genera copys y titulos con vision")
    ap.add_argument("--limit", type=int, default=20, help="cuantos productos en esta corrida")
    ap.add_argument("--sku", help="procesar solo este SKU")
    ap.add_argument("--titulos", action="store_true",
                    help="fase B: titulos de venta (data/titulos_productos.json) "
                         "en vez de descripciones de Dropi")
    ap.add_argument("--ml", action="store_true",
                    help="fase C: descripciones de Mercado Libre para el "
                         "comprador final (data/descripciones_ml.json)")
    ap.add_argument("--categoria", help="filtrar por categoria del Excel")
    ap.add_argument("--modelo", default=MODELO_DEFECTO)
    ap.add_argument("--pausa", type=float, default=1.0, help="segundos entre llamadas")
    args = ap.parse_args()
    if args.ml and args.titulos:
        log("ERROR: elige un solo modo (--ml o --titulos).")
        sys.exit(1)
    modo_ml = args.ml
    modo_titulos = args.titulos
    if modo_ml:
        ruta_salida, prompt = RUTA_ML, PROMPT_ML
    elif modo_titulos:
        ruta_salida, prompt = RUTA_TITULOS, PROMPT_TITULO
    else:
        ruta_salida, prompt = RUTA_JSON, PROMPT

    llave = leer_llave()
    catalogo = parsear_catalogo()
    fuente = candidatos_ml() if modo_ml else leer_excel()
    guardadas = cargar_json(ruta_salida)

    # En modo --titulos: que entrada vigente es SOLO generica de la
    # fase A (recomputada desde el hub); la vision puede mejorarla.
    deterministicos = {}
    if modo_titulos:
        if os.path.exists(RUTA_HUB):
            with open(RUTA_HUB, encoding="utf-8") as f:
                hub_prods = json.load(f).get("productos", [])
            for ph in hub_prods:
                if ph.get("sku"):
                    deterministicos[ph["sku"]] = mt.titulo_determinista(
                        ph.get("nombre"), ph.get("categoria_web", ""))

    pendientes = []
    for fila in fuente:
        s = fila["sku"]
        if s in guardadas:
            if not modo_titulos:
                continue
            if not pedido_mejorable(s, fila["nombre"], guardadas,
                                    deterministicos.get(s)):
                continue
        if args.sku and s != args.sku:
            continue
        if args.categoria and fila["categoria"].upper() != args.categoria.upper():
            continue
        p = catalogo.get(s) or {}
        if modo_ml:
            # el hub trae la foto original de POSGold (absoluta);
            # catalogo.js solo cubre lo publicado en la vitrina
            if fila.get("foto"):
                p = dict(p, foto=fila["foto"], es_full=True, origen="")
        if not p.get("foto"):
            continue
        pendientes.append((fila, p))
    pendientes.sort(key=lambda x: -x[0]["stock"])

    if not pendientes:
        log("Nada pendiente: todos los elegibles ya tienen "
            + ("titulo" if modo_titulos else "descripcion")
            + " (o el filtro no encontro productos).")
        return

    lote = pendientes[:args.limit] if not args.sku else pendientes
    modo_nombre = ("TITULOS (fase B)" if modo_titulos else
                   "DESCRIPCIONES ML (fase C)" if modo_ml else
                   "DESCRIPCIONES Dropi")
    log(f"pendientes: {len(pendientes)} | en esta corrida: {len(lote)} "
        f"| modelo: {args.modelo} | modo: {modo_nombre}")

    exitos, fallos = 0, 0
    for i, (fila, p) in enumerate(lote, 1):
        url = p["foto"] if p.get("es_full") else f"{p.get('origen', '')}/{p['foto']}"
        t0 = time.time()
        try:
            foto = descargar_foto(url, fila["sku"])
            texto = pedir_copy(llave, args.modelo, prompt, fila["nombre"],
                               fila["categoria"], foto)
            if modo_titulos:
                texto = limpiar_titulo(texto) if texto else ""
                valido = bool(texto) and validar_titulo(texto)
            elif modo_ml:
                texto = limpiar_texto(texto) if texto else ""
                valido = bool(texto) and validar_ml(texto)
            else:
                valido = bool(texto) and validar(texto, fila["nombre"])
            if valido:
                guardadas[fila["sku"]] = texto
                guardar_json(guardadas, ruta_salida)
                exitos += 1
                log(f"  [{i}/{len(lote)}] OK  {fila['sku']:16} "
                    + (texto[:46] if modo_titulos
                       else f"{fila['nombre'][:34]:34} ({len(texto)} chars, "
                            f"{time.time()-t0:.0f}s)"))
            else:
                fallos += 1
                log(f"  [{i}/{len(lote)}] DESCARTADO {fila['sku']} "
                    f"{fila['nombre'][:34]} (respuesta no valida)")
        except KeyboardInterrupt:
            log(f"\nInterrumpido. Progreso guardado: {exitos}.")
            return
        except Exception as e:
            fallos += 1
            log(f"  [{i}/{len(lote)}] ERROR {fila['sku']} {str(e)[:100]}")
        time.sleep(args.pausa)

    log(f"\nListo: +{exitos} " + ("titulos" if modo_titulos else "copys")
        + f" nuevos ({fallos} fallos). Total en el JSON: {len(guardadas)}.")
    if modo_titulos:
        log("Consume con: python hub/canal_ml.py --titulos "
            "(o dejanlo pasar para el cron; la fase A rellena el resto con "
            "python hub/mejorar_titulo.py --escribir).")
    elif modo_ml:
        log("Consume con: python hub/canal_ml.py --descripciones "
            "(o dejanlo pasar: el cron lo lleva en cada corrida).")
    else:
        log("Ahora corre gen_dropi.py para volcarlos al Excel de carga masiva.")


if __name__ == "__main__":
    main()
