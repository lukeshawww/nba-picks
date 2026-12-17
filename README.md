# Picks NBA (bot de estadísticas)

Cada día analiza la jornada de la NBA y publica una web con los props de jugador y de partido que se han cumplido en ~90% de los casos:

- **Jugadores, en tres niveles**, siempre con los hitos "X o más" de bet365 (puntos de 5 en 5; rebotes 3, 5, 7, 10, 13…; asistencias 3, 5, 7, 10, 13; triples, robos y tapones de 1 en 1; combinados de 5 en 5):
  - **Bajos (~90%):** cuotas de ~1,05–1,15, ideales para combinar.
  - **Valor (~75%):** pensados para cuotas de **1,35–1,50**.
  - **Altos (~50%):** cuotas de ~1,70–2,50.
  - Estadísticas: puntos, **puntos, rebotes y asistencias en el 1er cuarto** (solo titulares, calculados con la jugada a jugada; líneas 3, 5, 7… en puntos y 1, 3, 5… en rebotes y asistencias), rebotes, asistencias, triples, robos, tapones y combinados (P+R+A, P+R, P+A, R+A).
- **Combinada del día** (apartado propio): para cada selección muestra sus últimos 10 partidos (rival, fecha, minutos) y **por qué se ha elegido**: racha, media frente a la línea, tendencia, minutos, rival, si el partido pinta igualado o es favorito, back-to-back y bajas. Solo con picks de valor, uno por partido (dos en jornadas cortas, de equipos contrarios), hasta superar **cuota 5**. Muestra la cuota mínima total, que es el producto de las cuotas de cada selección.
- **Web por partidos:** la portada lista los partidos del día; al pulsar uno ves todo lo de ese partido (ganador, totales, bajas, seguros y valor).
- **Partido:** probabilidad de ganador y líneas alternativas de total de puntos (más de / menos de) al ~90%.
- **Contexto:** excluye a los lesionados ("Out"), marca a los dudosos y los back-to-back, avisa de bajas importantes de compañeros y de posibles palizas. Los días sin partidos indica cuándo es la próxima jornada.
- **Cuotas reales:** las de DraftKings para cada hito de jugador, gratis a través de la API pública de ESPN (mismo formato "X o más" que bet365).
- **Banca ficticia:** apuesta 10 € ficticios al día a la combinada (cuota ~6), cobrando las cuotas de DraftKings, y muestra el balance acumulado, la rentabilidad y un gráfico.
- **Historial:** al día siguiente corrige sus propios picks y muestra los % de acierto de cada nivel por ventanas de días (último día, 3, 7, 14, 30 días y temporada) y día a día.

**Coste: 0 €.** Usa las APIs públicas de ESPN (sin clave), GitHub Actions y GitHub Pages (gratis en repositorios públicos).

## Puesta en marcha (10 minutos, una sola vez)

1. Crea una cuenta en [github.com](https://github.com) si no tienes.
2. Crea un repositorio **público** nuevo (por ejemplo `nba-picks`). GitHub Pages es gratis solo en repos públicos.
3. Sube todos los archivos de esta carpeta al repositorio. Puedes hacerlo desde la web con *Add file → Upload files*, arrastrando también las carpetas `.github`, `bot` y `data`.
4. En el repositorio, ve a **Settings → Pages** y en *Source* elige **GitHub Actions**.
5. Ve a **Settings → Actions → General → Workflow permissions** y marca **Read and write permissions**. Guarda.
6. Ve a la pestaña **Actions**, elige *Picks NBA diarios*, pulsa **Run workflow** y espera unos 2 minutos.
7. Tu web estará en `https://TU_USUARIO.github.io/nba-picks/`. Guárdala en favoritos del móvil.

A partir de ahí se ejecuta sola **3 veces al día** (hora de Madrid):
- **09:37, revisión:** corrige los picks de la noche, liquida la combinada en la banca y actualiza el historial. No fija la combinada del día.
- **20:37 entre semana y 17:37 sábados y domingos:** publica la jornada y **fija la combinada del día**, con tiempo para apostar antes del primer partido.
- **00:37:** actualiza cuotas y lesiones de los partidos de madrugada.

Cada una tiene una **ejecución de respaldo** 45–75 minutos después. Si GitHub retrasa o se salta la principal (pasa a veces), el respaldo la hace; si no, termina en segundos sin tocar nada.

Los picks de los partidos ya empezados no cambian, y la combinada no cambia una vez publicada. Las ejecuciones no gastan nada: GitHub Actions es gratis en repositorios públicos y el bot no usa Claude ni ningún servicio de pago.

> Si el repositorio pasa 60 días sin actividad, GitHub pausa las tareas programadas. Como el bot guarda datos cada día, eso no debería pasar.

## Horarios fiables con cron-job.org (gratis)

GitHub ejecuta las tareas programadas cuando puede, y a veces con horas de retraso. Para que el bot se lance a la hora exacta, un servicio externo gratuito le da la orden a GitHub.

**1. Crea un token en GitHub** (solo puede lanzar este workflow):
- Ve a GitHub → tu foto → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
- **Name:** `cron nba-picks`. **Expiration:** 1 año.
- **Repository access:** *Only select repositories* → `lukeshawww/nba-picks`.
- **Permissions** → *Repository permissions* → **Actions: Read and write**.
- Pulsa *Generate token* y copia el token. No se lo pases a nadie, solo va en cron-job.org.

**2. En [cron-job.org](https://cron-job.org)** crea una cuenta gratis y añade 4 cronjobs (*Create cronjob*) con estos datos comunes:
- **URL:** `https://api.github.com/repos/lukeshawww/nba-picks/actions/workflows/picks.yml/dispatches`
- **Advanced → Request method:** `POST`
- **Advanced → Headers:**
  - `Authorization`: `Bearer TU_TOKEN`
  - `Accept`: `application/vnd.github+json`
  - `X-GitHub-Api-Version`: `2022-11-28`
- **Time zone:** `Europe/Madrid`

| Cronjob | Horario | Request body |
|---|---|---|
| NBA revisión | Todos los días, 09:37 | `{"ref":"main","inputs":{"modo":"revision"}}` |
| NBA tarde (L-V) | Lunes a viernes, 20:37 | `{"ref":"main","inputs":{"modo":"tarde"}}` |
| NBA tarde (S-D) | Sábado y domingo, 17:37 | `{"ref":"main","inputs":{"modo":"tarde"}}` |
| NBA noche | Todos los días, 00:37 | `{"ref":"main","inputs":{"modo":"noche"}}` |

Con *Test run* debe responder **204** (correcto). Las ejecuciones programadas de GitHub siguen activas como respaldo.

## Cómo leer la web

| Columna | Significado |
|---|---|
| **Selección** | `15+` = 15 o más (formato "hitos" de bet365). `Menos de 6.5` = 6 o menos. |
| **Prob.** | Probabilidad corregida por el modelo. No es el simple 9/10: tiene en cuenta muestra, minutos, rival y descanso. |
| **Cuota mín.** | Cuota a partir de la cual la apuesta tiene valor. Si bet365 paga menos, a la larga pierdes dinero aunque aciertes mucho. |
| **L10 / Temp.** | Veces que se habría cumplido en los últimos 10 partidos y en toda la temporada. |
| **Últimos 10** | Valor real de cada partido (verde = cumplido, rojo = fallado), del más antiguo al más reciente. |

## Ajustes (`config.toml`)

Todo es configurable sin tocar código. Las líneas de cada mercado están en `[lineas_over]`. Si ves en bet365 otros hitos (por ejemplo, los del 1er cuarto), cámbialos ahí. En `[valor]` y `[altos]` puedes mover la probabilidad objetivo: `prob_objetivo = 0.70` da cuotas justas de ~1,43, y `0.78` de ~1,28. Además: umbrales (90% en los últimos 10, 85% en la temporada, probabilidad mínima 88%), minutos mínimos, qué estadísticas analizar, las líneas de cada mercado, si excluir a los dudosos, el peso de la línea de mercado en los partidos, etc. Edita el archivo desde la web de GitHub (icono del lápiz) y se aplicará en la siguiente ejecución.

**Al empezar cada temporada nueva**, cambia `inicio_temporada` a la fecha del primer partido de temporada regular.

## Cómo calcula la probabilidad

Cada línea tiene tres señales:
- el acierto reciente ponderado (lo reciente pesa más);
- el acierto de la temporada;
- un modelo estadístico: ritmo por minuto × minutos previstos × rival, con back-to-back y riesgo de paliza.

El peso de cada señal **se aprende de los resultados reales**. Cada semana el bot evalúa todas las líneas de todos los jugadores en las jornadas pasadas (más de 170.000), cada una con los datos anteriores a su partido, y ajusta una calibración (`python -m bot.calibrate`).

Validado con jornadas que el ajuste no había visto:
- **Líneas fuertes:** la media 50/50 anterior se quedaba corta. Donde decía 92–96%, el acierto real fue del 98%. Ahora cuadra.
- **Historial bueno pero modelo en contra:** un 9/10 de un jugador muy irregular **no es un 90%**. En esos casos el acierto real fue del ~76%.

En los niveles valor y altos, el historial tiene que cuadrar con la probabilidad (`max_desacuerdo`). Así no salen líneas tipo 10/10 que la casa paga a ~1,05.

## Cuotas

- **DK 1,36:** cuota real de DraftKings para ese mismo hito, sacada de la API pública de ESPN (`bot/market.py`). "DK ≈" significa que DraftKings no ofrece esa línea exacta y se interpola entre sus dos líneas más cercanas.
- **bet365 ≈ 1,34 (DK 1,42):** estimación de lo que paga bet365 a partir de la cuota real de DraftKings: `1 + (DK − 1) × factor_bet365` (1,00 en `[casa]`: con las cuotas reales comparadas, bet365 paga de media como DraftKings), calibrado con cuotas reales comparadas. Varía según el mercado: a veces bet365 paga más que DK y a veces menos. Los niveles, la combinada, la banca y el reto usan esta cuota estimada de bet365.
- **≈ 1,39:** DraftKings no la ofrece y se estima con un margen de casa (`[casa] recorte`).
- **Justa:** 1 / probabilidad del modelo. Si la justa es menor que la cuota real, el modelo ve valor.

DraftKings no es bet365, pero es un mercado real y líquido, y sus cuotas de hitos se parecen a las europeas. Escribe la cuota de bet365 en el recuadro de cada pick y la web te dice si tiene valor.

## Modelo + mercado

Con los resultados reales del 1 al 3 de diciembre (381 picks con cuota de DraftKings), la cuota del mercado predijo mejor que el modelo. Cuando el modelo veía un pick mucho más probable que el mercado, acertaba bastante menos de lo que decía. Por eso:
- **Con cuota de DraftKings,** la probabilidad final es 80% mercado y 20% modelo (escala logit, quitando el margen de la casa; `[mercado_props]`).
- **En valor y altos se descartan los picks** donde modelo y mercado discrepan más de `max_desacuerdo_mercado`.
- **La combinada elige** donde modelo y mercado coinciden.
- **Cada día se guardan todas las cuotas** en `data/odds/`, para reajustar esta mezcla con todas las líneas cuando haya más datos.

## Picks de partido

Cada partido tiene sus propias apuestas, que se corrigen en el historial como "Partido bajos / valor / altos":
- **Bajos:** totales alternativos al ~90% y ganador si supera el 85%.
- **Valor y altos:** ganador cuando la cuota de DraftKings cae en el rango del nivel.

Si un día no se llega a cuota 4 con los partidos que hay (`cuota_minima`), no hay combinada y la banca no apuesta.

## Reto de 5 € a 1.000 €

Un pick al día de cuota ~1,5 (entre 1,40 y 1,60, solo con cuota real de DraftKings), reinvirtiendo lo ganado. Se elige el más fiable de ese rango: modelo y mercado de acuerdo y sin avisos de lesión. Se fija con la combinada, en la publicación de la tarde.
- **Titulares en duda:** el reto y la combinada evitan el ganador de un partido si cualquiera de los dos equipos tiene un titular en duda, y los picks de jugador si un compañero clave suyo está en duda.
- **Nada se fija antes de las 17:00** (`hora_minima_fijar`): los partes de lesiones salen durante el día.
- **Días sin apuesta:** se marcan con `"sin_apuesta": true` en `data/reto_real.json`.
- **Hasta 100 €** se apuesta todo el saldo; después, el 50% (`[reto]` en `config.toml`).
- **Si se pierde,** empieza otro intento con 5 €. La web lleva el número de intento, la racha y lo puesto en total.
- **Saldo y cuotas reales:** apúntalos en `data/reto_real.json` (por ejemplo `{"2026-12-05": {"cuota": 1.47, "saldo_tras": 10.80}}`). Mandan sobre cualquier estimación; se puede editar desde la web de GitHub.
- **Las cuentas:** cada pick sale ~2 de cada 3 veces, así que llegar a 100 € (9 aciertos seguidos) pasa ~1 de cada 40 intentos.

## Banca ficticia

Cada día se apuestan `apuesta_diaria` (10 €) ficticios a la combinada del día (`cuota_objetivo` 6), desde la fecha `inicio` de `[banca]`. Se cobra el producto de las cuotas de DraftKings de las selecciones (o la estimada si no la hay). Si un jugador no juega, esa selección se anula (cuota 1), como en bet365. El registro se guarda en `data/banca.csv`.

## Fiabilidad (backtest)

`python -m bot.backtest --desde 2026-11-06 --hasta 2026-11-27` simula el bot en jornadas pasadas:

| | Picks | Acierto real | Prob. media del modelo |
|---|---|---|---|
| Jugador · bajos | 1.612 | **92,1%** | 93,5% (cuota justa media 1,07) |
| Jugador · valor | 1.409 | **72,2%** | 72,6% (cuota justa media 1,38) |
| Jugador · altos | 1.423 | **57,1%** | 54,3% (cuota justa media 1,85) |
| Combinada del día (cuota ≥5) | 21 jornadas | 3/21 | 18,9%; sus selecciones acertaron 75,4% (previsto 74,1%) |

Nota: la calibración se ha aprendido con estas mismas jornadas, así que su validación honesta es la de la sección anterior. Con 3 semanas de datos, el número de combinadas acertadas es sobre todo suerte. El historial real de la web es la referencia que irá contando.

## Ejecutarlo en tu ordenador (opcional)

```bash
pip install -r requirements.txt
python -m bot.main                     # jornada de hoy
python -m bot.main --fecha 2026-12-01  # otra fecha
```

La web se genera en `site/index.html`.

## Estructura

```
bot/espn.py      descarga de ESPN (calendario, box scores, lesiones, líneas DraftKings)
bot/data.py      histórico de la temporada en data/*.csv (incremental)
bot/props.py     análisis de props de jugador
bot/games.py     ganador y totales (ratings ataque/defensa + mercado)
bot/tracker.py   guarda picks y los corrige con el resultado real
bot/report.py    genera la web
bot/backtest.py  simulación en jornadas pasadas
```

## Aviso

Esto es análisis estadístico, no una garantía ni un consejo financiero. Un 90% falla 1 de cada 10 veces, y en combinadas los fallos se multiplican: 5 selecciones al 90% salen juntas solo el 59% de las veces. Juega solo lo que puedas permitirte perder. +18.
