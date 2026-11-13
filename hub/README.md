# Hub — catálogo maestro y adaptadores de canal (mini-VTEX)

El **hub** es la capa intermedia entre POSGold (el ERP/POS de la tienda) y los
canales de venta. Cada canal (la vitrina de GitHub Pages, Mercado Libre, y los
que vengan) lee del mismo catálogo maestro; nadie habla directo con POSGold.

```
POSGold (ERP: inventario, costos, ventas físicas)
   │  pull bajo demanda (construir_hub.py)
   ▼
┌─────────────────── HUB ───────────────────┐
│  1. Catálogo maestro (hub/productos.json) │
│  2. Reglas por canal (precio, stock,      │
│     rentabilidad, elegibilidad)           │
│  3. Adaptadores:                          │
│     ├─ canal_web  → catalogo.js (vitrina) │
│     ├─ canal_ml   → Mercado Libre (MCO)   │
│     └─ (canal_X   → futuros marketplaces) │
└───────────────────────────────────────────┘
```

Estado actual: **fase 0 y 1 construidas**. Véase `docs/plan_hub.md` para el
plan completo (fases 2–4: backend de webhooks, OMS, panel unificado).

---

## Archivos

| Archivo | Qué es | ¿Al repo? |
|---|---|---|
| `hub/construir_hub.py` | Genera el catálogo maestro desde POSGold + Excel de costos | Sí (código) |
| `hub/canal_ml.py` | Adaptador de Mercado Libre: altas, pausas, stock, precios | Sí (código) |
| `hub/ml_diagnostico.py` | Diagnóstico de categorías, atributos y publicaciones; no publica | Sí (código) |
| `data/categorias_ml.json` | Mapa curado de palabras → categoría ML y fallback | Sí (sin costos) |
| `data/marcas_ml.json` | Marcas conocidas por SKU o palabra | Sí (sin costos) |
| `data/titulos_productos.json` | Títulos curados por SKU (fase A determinista + visión + dueña; lo existente nunca se pisa) | Sí (sin costos) |
| `data/descripciones_ml.json` | Copys ML por SKU (fase C con visión, comprador final; lo existente nunca se pisa) | Sí (sin costos) |
| `qa_ml.py` | QA offline del adaptador (precios, atributos, payloads, estado) | Sí |
| `hub/productos.json` | **El catálogo maestro, SIEMPRE trae costos** | **NUNCA** (gitignored) |
| `hub/ml_token.enc` | Refresh token de ML cifrado (AES-256-CBC + PBKDF2) | Sí (cifrado) |
| `data/canal_ml.json` | Estado del canal ML: SKU → listing, precios, stock publicado | Sí (sin costos) |
| `.github/workflows/sync-ml.yml` | Cron de ML en Actions (4×/día, zero-touch: sincroniza y publica hasta 5 altas por corrida) + dispatch a mano | Sí |

Regla de oro: `hub/productos.json` y los reportes de plan viven fuera del repo
porque contienen costos. La consola de los scripts nunca imprime valores de
costo (solo conteos y porcentajes).

---

## Uso

### Fase 0 — catálogo maestro

```bash
python hub/construir_hub.py                 # POSGold + PRODUCTOS*.xlsx más reciente
python hub/construir_hub.py --costos RUTA   # Excel de costos explícito
python hub/construir_hub.py --salida RUTA   # destino distinto (pruebas)
python hub/mejorar_titulo.py --vista 40     # fase A: muestra antes->después
python hub/mejorar_titulo.py --escribir     # fase A: llena data/titulos_productos.json
```

Reutiliza las primitivas de `sync_posgold.py` (login JWT, `GetProduct_V6`,
lectura del Excel por nombre de columna, cache de slugs) para que hub y
vitrina nunca diverjan. Trae **todo** el inventario (activos y agotados:
un canal necesita saber cuándo pausar, no solo cuándo aparece stock).

### Fase 1 — Mercado Libre

```bash
python hub/canal_ml.py --autorizar      # primera vez: OAuth → refresh token en .env
python hub/canal_ml.py --prueba         # valida credenciales (/users/me + tags)
python hub/canal_ml.py --dry-run        # el plan sin llamar a ML (ni token)
python hub/canal_ml.py --reconciliar    # reconstruye data/canal_ml.json desde ML
python hub/canal_ml.py --sincronizar    # pausas/activaciones/stock/precio
python hub/canal_ml.py --publicar 5     # crea hasta 5 publicaciones nuevas
python hub/canal_ml.py --titulos        # aplica titulos curados a lo publicado
python hub/canal_ml.py --descripciones  # sincroniza descripciones (idempotente, desc_sha)
python hub/canal_ml.py --sincronizar --titulos --publicar 3   # corrida completa
```

(sin banderas = dry-run: muestra el plan y un `reportes/plan_ml_*.json`)

Antes de la primera alta, `--publicar` reconcilia solo si el estado está vacío
o no conoce los tags del vendedor. También se puede forzar con `--reconciliar`.
Los avisos de SKU desconocido quedan marcados como `origen: externo` y **no**
se pausan automáticamente.

Diagnóstico y payloads sin publicar:

```bash
python hub/ml_diagnostico.py                 # 5 SKUs de muestra vigentes, endpoints públicos
python hub/ml_diagnostico.py --sku 00711 --sku 04557
python hub/ml_diagnostico.py --payloads      # payloads completos, no publica
python hub/ml_diagnostico.py --con-token     # usa SOLO ML_ACCESS_TOKEN (no rota)
python qa_ml.py                              # QA offline, sin red ni costos
```

---

## Configuración (`.env`)

| Variable | Default | Qué hace |
|---|---|---|
| `ML_CLIENT_ID` / `ML_CLIENT_SECRET` | — | Credenciales de la app en [developers.mercadolibre.com.co](https://developers.mercadolibre.com.co/devcenter) |
| `ML_REFRESH_TOKEN` | — | Se guarda solo tras `--autorizar` (rota en cada uso) |
| `ML_ACCESS_TOKEN` | — | Modo dev: token pegado a mano, dura ~6 h, no rota |
| `ML_TOKEN_KEY` | `COSTOS_KEY` | Llave AES para `hub/ml_token.enc` |
| `ML_SITE_ID` | `MCO` | Sitio de ML (Colombia) |
| `ML_TIPO_PUBLICACION` | `gold_special` | Clásica (`gold_special`), Gratuita (`silver`) |
| `ML_PRECIO_REDONDEO` | `100` | Redondeo del precio ML (COP) |
| `ML_COMISION_PCT` | `15` | Comisión ML (15% en juguetes) |
| `ML_PASARELA_PCT` | `5` | Pasarela de pago (5%) |
| `ML_ENVIO_COSTO` | `10000` | Costo envío gratis asumido por vendedor |
| `ML_MARGEN_MINIMO` | `0.25` | Utilidad/costo mínima (después de comisión) para publicar |
| `ML_STOCK_MINIMO` | `2` | No publicar productos con menos existencias |
| `ML_STOCK_MAXIMO` | `99` | Techo publicado (no regala el inventario real) |
| `ML_LIMITE_ALTA` | `5` | Altas máximas por corrida |
| `ML_PRECIO_MINIMO` | `0` | No publicar por debajo de este precio |
| `ML_CATEGORIAS_EXCLUIDAS` | `cacharro` | Slugs de `categoria_web` vetados en ML |
| `ML_VALIDAR` | `1` | Valida el payload con `POST /items/validate` antes del alta |
| `ML_NO_ROTAR` | — | `1` exige `ML_ACCESS_TOKEN`; nunca refresca el token |

Los `ML_*` también se aceptan como variables de proceso (así los inyecta el
workflow desde los secrets de Actions).

---

## Cómo decide el canal (reglas ML)

**Alta** — un producto entra si: está en el catálogo maestro como `vendible`
(activo + existencias + precio + categoría vendible + no duplicado), tiene
foto, cumple el stock mínimo, la categoría no está excluida, tiene costo
conocido y pasa la guardia de rentabilidad. Sin costo conocido **no** se
publica (misma regla dura de la vitrina).

**Precio ML** = (Precio 5 + `ML_ENVIO_COSTO`) / (1 − `ML_COMISION_PCT` − `ML_PASARELA_PCT`), redondeado.
Precio 5 ya incluye ganancia + IVA. ML cobra 15% comisión + 5% pasarela = 20% total.
Juguetería Taiwan asume envío gratis: paga $10.000 por envío (desde el 11-11-2026; antes $23.000).
La guardia exige que `precio × (1 − comisión − pasarela) − costo` deje al menos
`ML_MARGEN_MINIMO` sobre el costo; si no, el producto se salta y queda
anotado en el plan.

**Ciclo de vida** — pausar antes que nada: producto ausente, inactivo o
agotado en POSGold → publicación `paused` (nunca se finaliza: es destructivo).
Vuelve el stock → `active`. Cambia stock/precio → `PUT /items/{id}` con solo
los campos que cambiaron.

**Categorización** — primero el mapa curado `data/categorias_ml.json`
(palabras → categoría), luego `domain_discovery/search` y, si ninguna
candidata es de juguetes, el fallback `MCO1910` (Otros, dominio
`MCO-TOYS_AND_GAMES`). Se descartan dominios de otras ramas (colmenas,
cajones de madera, pianos reales, juguetes de mascotas) y categorías con
`listing_allowed=false`.
La caché vive en `data/canal_ml.json`; su versión se invalida sola al cambiar
el criterio.

**Atributos** — se leen de `/categories/{id}/attributes`. BRAND, MODEL,
MANUFACTURER, SELLER_SKU, GTIN e ITEM_CONDITION se llenan con datos reales;
si falta un requerido que el adaptador no sabe responder, el producto **no
se publica** y queda anotado en `faltantes` con la categoría y el atributo.
Dos atributos obligatorios tienen valor por defecto honesto
(`_valor_defecto_req`): `IS_FACTORY_KIT` = No (juguetes sueltos, no kits de
fábrica) y `POWER_SUPPLY_TYPE` se lee del nombre del producto
(pilas/luz/sonido/electrónico/gira → Batería; si no, Operación manual).
GTIN solo viaja si es un EAN-13 con dígito verificador válido; las
categorías que lo exigen sin EAN en el hub (p. ej. cubos de Rubik en UP)
van a `ignorados` y el plan deja de intentarlas.

**Títulos** — ML rechaza títulos de una sola palabra o demasiado cortos
(`item.title.minimum_length`: "pide marca, modelo o categoría").
`completar_titulo_ml()` los completa con el nombre de la categoría y la
marca hasta 40 caracteres, siempre respetando el máximo de la categoría.

**Títulos curados (fase A/B)** — el título de un canal viene de
`titulo_final()`: si el SKU tiene título en `data/titulos_productos.json`
manda ese; si no, la limpieza determinística de `hub/mejorar_titulo.py`
(tildes de diccionario, medidas `20*20CM → 20x20cm`, `X 50 → x50`,
capitalización natural, sin reordenar palabras). La fase B
(`gen_descripciones.py --titulos`) propone títulos leyendo la foto real
con las mismas guardias anti-inventar de las descripciones. Regla
"mejorable": la visión solo reemplaza una entrada que sea EXACTAMENTE el
genérico determinista de la fase A; las correcciones de la dueña jamás
se pisan. Piloto corrido 31-10-2026: 99 títulos por foto (revisión
antes→después en `reportes/titulos_faseB_revision.csv`; 82 elegibles
pendientes del siguiente lote). OJO: en este catálogo las palabras
repetidas suelen ser legítimas (Ula Ula, Taki Taki, Yey Yey, Ugy Ugy):
nunca colapsarlas automáticamente. El modo `--titulos` del adaptador
aplica la curación a las publicaciones existentes (`PUT /items` con solo
`title`) y el cron lo lleva en cada corrida; nunca toca externos ni
ignorados (esos ya los renombró/escondió la dueña a mano). Las
publicaciones del flujo User Products se actualizan con `family_name`
(doc de ML); las legacy con `title`. Si ML rechaza un título
(p. ej. ítems con ventas, donde queda congelado), el estado guarda
`titulo_error` con el título deseado y no se reintenta hasta que el
deseado cambie.

**Descripciones de comprador final (fase C, 11-11-2026)** —
`gen_descripciones.py --ml` genera copys para ML leyendo la foto real
(`data/descripciones_ml.json`): el lector es el comprador (regalo, uso
en familia) y el prompt PROHÍBE lenguaje de reventa (revendedor,
dropshipper, mayorista, WhatsApp) y de inventar specs. `descripcion_ml()`
usa, en orden: copy de la fase C → copy de Dropi sin pie ni reventa
(`sin_enfoque_revendedor`) → fallback estructurado con datos reales del
hub. El modo `--descripciones` sincroniza TODAS las publicaciones de
forma idempotente (guarda el sha1 del texto enviado en `desc_sha`; POST
si el ítem no tenía descripción y PUT si ya la tenía). Corrida completa
11-11-2026: 729 copys (0 fallos de visión) y 618/679 publicaciones
actualizadas; 60 quedaron sin poder escribirse porque ML las tiene en
estado no editable (ver estado del canal abajo).

**User Products** — si `/users/me` trae el tag `user_product_seller`, el alta
usa `family_name` y omite `title`; sin el tag usa el flujo legacy con `title`.
Cada SKU es un ítem (sin variaciones inventadas). La descripción se crea
después del ítem con `POST /items/{id}/description`.

---

## Tokens: rotación obligatoria

El OAuth de ML **rota el refresh token en cada uso** (el access token dura
~6 h). Un secret fijo de GitHub moriría en la segunda corrida. Por eso:

1. Cada `refrescar_token()` guarda el refresh NUEVO en `hub/ml_token.enc`
   (AES-256-CBC + PBKDF2 con `ML_TOKEN_KEY` o `COSTOS_KEY`) y en `.env` local.
2. `sync-ml.yml` commitea el blob cifrado: la siguiente corrida siempre
   arranca con el token vigente.
3. Orden de lectura: blob cifrado → `.env` → error con instrucciones de
   `--autorizar`.

**GOTCHA (31-10-2026, corregido en 5824eb7)**: `cargar_token_cifrado()`
armaba el `openssl` como `openssl -d enc …` (el `-d` ANTES del subcomando
`enc`): openssl lo rechazaba con `Invalid command '-d'` y el descifrado
fallaba SIEMPRE y en silencio — la corrida caía entonces al
`ML_REFRESH_TOKEN` del secret (ya rotado durante la campaña) y moría con
`HTTP 401` justo en "Sincronizar y publicar en Mercado Libre". La forma
correcta es `openssl enc -d …`. Aprendizajes de esa corrida:

- El blob vigente se descifra con la llave `ML_TOKEN_KEY` (verificado:
  `COSTOS_KEY` NO lo descifra). El workflow exporta ambas (`ML_TOKEN_KEY`
  y, de respaldo, `COSTOS_KEY` desde 840240f); ambos secrets deben
  coincidir con el `.env` local desde el que se cifró.
- Un **re-run** de una corrida fallida usa SIEMPRE el commit con el que
  nació (el workflow y el código viejos); para probar un arreglo hay que
  **dispatchar una corrida nueva** desde Actions.
- El paso falla en segundos (< 1 s): si "Sincronizar y publicar" muere
  sin haber hablado con ML, rastrear el descifrado, no el API.

Si ML rechaza el refresh (`HTTP 401` en `/oauth/token`), vuelve a autorizar:
`python hub/canal_ml.py --autorizar`.

Modo sin rotación (pruebas): pega un `ML_ACCESS_TOKEN` temporal en `.env` y
pon `ML_NO_ROTAR=1`. Con esa bandera el script nunca llama al refresh; si falta
el access token, aborta con instrucciones. `hub/ml_diagnostico.py --con-token`
también usa solo el access token.

---

## Puesta en marcha

1. App creada y autorizada (29 oct 2026) en
   [developers.mercadolibre.com.co](https://developers.mercadolibre.com.co/devcenter)
   con la cuenta vendedora de la tienda.
2. Configurar `ML_CLIENT_ID`, `ML_CLIENT_SECRET` y (opcional para la primera
   vez) `ML_REFRESH_TOKEN` en los secrets del repo, y `ML_TOKEN_KEY`.
3. `python hub/canal_ml.py --autorizar` (local) → `--prueba` →
   `python hub/ml_diagnostico.py --con-token` (tags e inventario actual) →
   `python hub/ml_diagnostico.py --payloads` (payloads completos) →
   `python qa_ml.py` → `--publicar 1` y revisar la moderación antes de subir
   a 2-3. Si ML pide un atributo nuevo, el alta lo lista en `faltantes` y se
   agrega al producto o al mapa curado, nunca se inventa.
4. **Listo y zero-touch (31 oct 2026)**: `sync-ml.yml` corre con cron 4×/día
    (12:15, 13:15, 0:15, 1:15 UTC = 07:15, 08:15, 19:15, 20:15 CO). Desde
    31-10-2026 las corridas programadas quedaron solas: sincronizan el canal
    (pausas/activaciones/stock/precio) y publican hasta 5 altas nuevas por
    corrida — nadie da clic; si ML deja una alta en moderación (`paused`), la
    corrida siguiente la activa. La cantidad la resuelve el fallback
    `${{ inputs.publicar || '5' }}` del workflow: sin él, el input vacío del
    schedule llegaba como `--publicar ""` y moría en el argparse de
    `canal_ml.py` (sin elegibles el alta no hace nada, así que 5 es el tope,
    no el mínimo). El dispatch manual sigue disponible (`publicar` = cuántas
    altas crear; 0 = solo sincronizar). Primera corrida verde completa
    31-10-2026: sincronizó el canal, rotó el token y commitea
    `data/canal_ml.json` + `hub/ml_token.enc`.
    Si una corrida falla, dispatchar una NUEVA (el re-run usa el commit viejo).

## Estado del canal ML (11-11-2026)

Campaña de altas de fase 1 **completa**: 679 publicaciones en
`data/canal_ml.json` (660 `active`, 19 `paused`), QA `qa_ml.py` 99/99
(con las pruebas de la fase C). Descripciones de comprador final
publicadas: **618 de 679**; 60 quedaron bloqueadas porque ML tiene el
ítem en estado no editable (`item.price.not_modifiable` +
"To add a description the item status should be one of [not_yet_active,
active, paused, payment_required]"): misma causa de raíz que el grupo
conocido, creció de 10 a ~60 ítems — solo manual en el panel de ML
(cada corrida lo reintenta en vano hasta liberarlos allá). OJO: un PUT
que toque precio sin stock ya no viaja: el adaptador envía
`price` + `available_quantity` SIEMPRE juntos (ML rechaza el PUT de
precio solo con 400).

- **Altas recién creadas en `paused`** (3 al 01-11: `04557`,
  `2023100269793`, `6603888928066`): esperando moderación de ML; el sync
  las activa en la corrida siguiente (patrón confirmado: el alta se crea,
  la activación entra en la pasada siguiente).
- **Atascadas en `item.status.not_modifiable`** (10): ML no permite cambiar
  el estado por API (moderación colgada o transición vedada). Solo manual
  en el panel de ML — cada corrida lo reintentará en vano hasta que se
  liberen allá: 01389, 01476, 01731, 02110, 02280, 02418, 02419, 02896,
  02973 y 03119 (llaveros, trompos, rummy, encajable, caja didáctica).
- **`ignorados`** (excluidos del plan para siempre, el canal persiste la
  lista en el estado): `001309` Abeja Baston Bolsa (ignorado preexistente,
  queda `paused`) y `02039` Cubo Rubik Soma Madera (la categoría UP de
  cubos exige GTIN y el producto no trae EAN válido).
- Lecciones de la campaña, ya en código: los 14 SKUs rechazados se
  arreglaron con `_valor_defecto_req` (atributos con valor honesto por
  defecto) y `completar_titulo_ml` (títulos de una palabra). Gotcha para
  mantenerlo: **`sp.sin_acentos()` devuelve MAYÚSCULAS sin tildes** — toda
  comparación de nombres de valor ML (`_valor_requerido`,
  `_valor_defecto_req`) se normaliza con esa misma función en ambos lados;
  comparar en minúscula nunca hace match.

## Estado de la integración POSGold (21-10-2026)

> **Decisión de alcance — Juguetería Taiwan (23-10-2026):** la integración
> es **solo sincronización de productos** (fases 0+1 de este hub). La
> gestión de pedidos queda en la plataforma de Mercado Libre: los pedidos
> NO se empujan a POSGold. Por eso los endpoints de pedidos y los webhooks
> Inactivos que siguen **no bloquean nada**, y el correo a GoldPOS
> ([`../docs/correo_goldpos.md`](../docs/correo_goldpos.md)) queda
> **archivado como plan B** — no se espera respuesta para el alcance
> vigente.

- **Funcionando:** `LoginJWTToken`, `GetProduct_V6` (bodega 2, JWT por
  corrida) — base de `construir_hub.py` y del cron de la vitrina.
- **Registrados pero Inactivos en la cuenta** (panel Desarrollador →
  Api Logs, 8 registros): 5 endpoints de creación de pedidos
  (`PedidoWebCreateAnonimo_v3/_v5`, `PedidoCreateExternal`,
  `PedidoCreateExternal_Anonimo`, `PedidoCreate_PluginWordPress`),
  `PedidoGestionApi/CrearPedido` y `CiudadApi/CiudadesGet`. Verificado:
  `CiudadesGet` responde 404 con JWT válido. Eran la base de la fase 3
  (OMS), hoy fuera de alcance por decisión de la empresa (ver recuadro
  arriba): el correo queda archivado como plan B en
  `../docs/correo_goldpos.md`.
- **Webhooks**: la sección existe (Desarrollador → WebHooks) pero está
  vacía; pedir catálogo de eventos. Si algún día se activan (fase 2
  futura, hoy fuera de alcance), reemplazarían el polling.
- **Token maestro** de la empresa (Empresa → Token): guardado en `.env`
  como `POSGOLD_API_TOKEN` (local, gitignored, jamás al repo; el cron no
  lo usa todavía).

Referencias: [guía de productos ML](https://developers.mercadolibre.com.co/es_ar/guia-para-producto) ·
[API docs ML](https://developers.mercadolibre.com.co/es_ar/api-docs-es) ·
[colección Postman de POSGold](https://www.postman.com/posgold-desarrollo/posgold-api)
(documenta 3 endpoints: `LoginJWTToken`, `GetProduct_V6` y
`JWTValidateToken`; los detalles viven en `info taiwan.txt` y en los
rastros de `.firecrawl/`) · plan completo en
[`docs/plan_hub.md`](../docs/plan_hub.md) · correo a GoldPOS (archivado
como plan B) en [`docs/correo_goldpos.md`](../docs/correo_goldpos.md).
