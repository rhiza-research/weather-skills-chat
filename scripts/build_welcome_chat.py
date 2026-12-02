"""Write the welcome tour's example chat to backend/open_webui/welcome_chat/chat.json, and its
translations beside it as chat.fr.json and chat.es.json.

The welcome tour gives each user their own copy of this chat. It asks for last week's
rainfall in Ghana as a map, then for the total in Accra. The tool calls, their output and
the files in welcome_chat/artifacts.zip come from running the same skills for 23-29 November
2026 on NOAA CPC RFE2:

    resolve_region GHA --geojson intermediate_results/ghana.geojson
    rfe_fetch --start-time 2026-11-23 --end-time 2026-11-29 --bbox 11.4/-3.5/4.5/1.4 \
        -o intermediate_results/rfe_ghana_daily.zarr
    clip_region, aggregate_temporal --period weekly, convert_to_totals, plot (the spec below),
    point_value --point 5.6037,-0.1870,accra --max-distance 0.15

To change the conversation, edit this file and run it with any Python 3:

    python3 scripts/build_welcome_chat.py

The figure keeps its provenance inside the PNG, so replace the artifacts only with files the
skills wrote. The server swaps in the user's model and new message ids when it copies the chat.
"""

import html
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "backend/open_webui/welcome_chat/chat.json"

MAP = "ghana_rainfall/ghana_rfe2_rainfall_2026-11-23_29.png"
SPEC = """local ws = import 'ws.libsonnet';
local inputs = std.extVar('inputs');
local bbox = inputs.OBS.bbox;
{
  data: [
    { type: 'heatmap', x: '@OBS.lon', y: '@OBS.lat', z: '@OBS.precip.isel(time=0)', coloraxis: 'coloraxis' },
  ] + ws.basemap(bbox),
  layout: ws.map(bbox) + ws.classBar(ws.palettes.ppt_week, 'mm') + {
    title: { text: 'Ghana weekly rainfall total (NOAA CPC RFE2), 23–29 Nov 2026' },
  },
}"""

WEEKLY_INSPECT = """Dimensions:
  time: 1
  latitude: 66
  longitude: 46

Coordinates:
  latitude (latitude) float32 [degrees_north]
    4.7, 4.8, 4.9, 5, 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7, 5.8, …, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8, 10.9, 11, 11.1, 11.2  (66 values)
  longitude (longitude) float32 [degrees_east]
    -3.3, -3.2, -3.1, -3, -2.9, -2.8, -2.7, -2.6, -2.5, -2.4, -2.3, -2.2, …, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1, 1.1, 1.2  (46 values)
  time (time) datetime64[ns]
    2026-11-23

Data variables:
  precip (time, latitude, longitude) float64 1 × 66 × 46 [mm]
    long_name: Total precipitation
    standard_name: lwe_thickness_of_precipitation_amount
    cell_methods: time: sum
    aggregation_period: 7 day
    data_interval: 7 day
    finite 2093/3036  min 0  max 148.078  mean 13.5237
    sample: 37.7174, 40.4916, 41.3259, 40.2257, 39.7792, 44.434, 38.8786, 18.982, 35.1053, 50.3544, 39.6784, 28.68, 39.0131, 35.2346, 37.9089, 59.7478, 54.7868, 35.6381, 19.1482, 21.2658, 26.4128, 39.379, 44.5009, 43.6075, …  (24 of 2093 finite cells)

Attributes:
  Conventions: CF-1.13
  weather_skills_source: noaa-cpc-rfe2
  weather_skills_input_path: intermediate_results/rfe_ghana_weekly_mm.zarr"""

ACCRA_INSPECT = """Dimensions:
  station_id: 1
  time: 1

Coordinates:
  grid_latitude (station_id) float64 [degrees]
    5.6
  grid_longitude (station_id) float64 [degrees]
    -0.2
  latitude (station_id) float32
    5.6037
  longitude (station_id) float32
    -0.187
  station_id (station_id) <U5
    accra
  time (time) datetime64[ns]
    2026-11-23

Data variables:
  precip (station_id, time) float64 1 × 1 [mm]
    long_name: Total precipitation
    standard_name: lwe_thickness_of_precipitation_amount
    cell_methods: time: sum
    aggregation_period: 7 day
    data_interval: 7 day
    finite 1/1  min 0  max 0  mean 0
    sample: 0

Attributes:
  Conventions: CF-1.13
  weather_skills_source: noaa-cpc-rfe2
  featureType: timeSeries
  weather_skills_input_path: intermediate_results/accra_weekly_mm.zarr"""


def skill(script, argv, stdout="", stderr=""):
    """A skill's result as the tool runner returns it."""
    return json.dumps(
        {
            "ok": True,
            "exit_code": 0,
            "stdout": stdout,
            "stderr": stderr,
            "script": script,
            "cwd": "/workspace/chat",
            "argv": argv,
        }
    )


def call(n, name, args, result, seconds):
    """One finished tool call, written the way the chat server writes it."""
    arguments = html.escape(json.dumps(json.dumps(args)))
    return (
        f'\n<details type="tool_calls" done="true" id="call_welcome_{n}" name="{name}" '
        f'arguments="{arguments}" result="{html.escape(json.dumps(result))}" files="" '
        f'duration="{seconds}">\n<summary>Tool Executed</summary>\n</details>\n'
    )


def argv_call(n, name, script, argv, display, seconds, stdout="", stderr="", **extra):
    return call(n, name, {"argv": argv, "display": display, **extra}, skill(script, argv, stdout, stderr), seconds)


PLAN_EN = """
Here's my plan:

- **Place:** Ghana, clipped to the national border
- **Data:** NOAA CPC RFE2 daily rainfall, a satellite and rain gauge estimate on a 0.1° grid, added up into a weekly total in mm
- **Period:** last week, Monday 23 to Sunday 29 November 2026. RFE2 is published through 29 November, so the whole week is in.
- **View:** one map of the week's total rainfall

Reply **go** to run it, or tell me what to change."""

MAP_EN = """
Here's the total rainfall over Ghana for last week, Monday 23 to Sunday 29 November 2026, from NOAA CPC RFE2.

- **Average across Ghana:** 13.5 mm
- **Wettest grid cell:** 148 mm

I haven't looked at the map itself, so check that it shows what you expected. The map is in the **ghana_rainfall** folder, and the data behind it is in **intermediate_results**."""

ACCRA_EN = """
None. RFE2 has **0 mm** for 23–29 November in the grid cell over Accra, centred at 5.6°N, 0.2°W.

That cell is about 11 km across and comes from satellite and rain gauge data, not from a gauge in the city, so a light shower in one part of Accra could be missed."""


def turns(_):
    """The conversation, with _ translating what the user reads."""
    plan = "".join(
        [
            argv_call(
                1, "resolve_time", "resolve.py", ["last-week", "--emit", "iso"],
                _("Working out the dates for last week"), 3,
                stdout="2026-11-23/2026-11-29", stderr="as_of=2026-11-30",
                activity=_("Checking the dates and the latest RFE2 day"),
            ),
            argv_call(
                2, "rfe_fetch", "fetch.py", ["--probe-latest"],
                _("Checking the latest day RFE2 has published"), 8, stdout="2026-11-29",
            ),
            _(PLAN_EN),
        ]
    )

    map_reply = "".join(
        [
            argv_call(
                3, "resolve_region", "resolve.py", ["GHA", "--geojson", "intermediate_results/ghana.geojson"],
                _("Finding Ghana's border"), 5,
                stdout="11.173299999994924/-3.255420000001322/4.736720000000787/1.191779999999198",
                stderr="Wrote 1 boundary polygon(s): intermediate_results/ghana.geojson",
                activity=_("Fetching RFE2 for Ghana"),
            ),
            argv_call(
                4, "rfe_fetch", "fetch.py",
                ["--start-time", "2026-11-23", "--end-time", "2026-11-29", "--bbox", "11.4/-3.5/4.5/1.4",
                 "-o", "intermediate_results/rfe_ghana_daily.zarr"],
                _("Fetching RFE2 daily rainfall for 23–29 November"), 7,
                stderr="rfe-fetch: fetching 7 day(s) 2026-11-23 -> 2026-11-29 from "
                "https://ftp.cpc.ncep.noaa.gov/fews/fewsdata/africa/rfe2/geotiff/\n"
                "Wrote: intermediate_results/rfe_ghana_daily.zarr (precip mm day-1)",
            ),
            argv_call(
                5, "clip_region", "clip.py",
                ["-i", "intermediate_results/rfe_ghana_daily.zarr", "-o", "intermediate_results/rfe_ghana_daily_clip.zarr",
                 "--geojson", "intermediate_results/ghana.geojson"],
                _("Clipping to Ghana's border"), 8,
                stderr="Wrote: intermediate_results/rfe_ghana_daily_clip.zarr (precip mm day-1)",
            ),
            argv_call(
                6, "aggregate_temporal", "aggregate.py",
                ["-i", "intermediate_results/rfe_ghana_daily_clip.zarr", "-o", "intermediate_results/rfe_ghana_weekly.zarr",
                 "--period", "weekly", "--end-time", "2026-11-30"],
                _("Grouping the days into one week"), 7,
                stderr="Wrote: intermediate_results/rfe_ghana_weekly.zarr (precip mm day-1)",
            ),
            argv_call(
                7, "convert_to_totals", "convert_to_totals.py",
                ["-i", "intermediate_results/rfe_ghana_weekly.zarr", "-o", "intermediate_results/rfe_ghana_weekly_mm.zarr"],
                _("Turning the daily rate into a weekly total in mm"), 7,
                stderr="Wrote: intermediate_results/rfe_ghana_weekly_mm.zarr (precip mm)",
            ),
            argv_call(
                8, "inspect_zarr", "inspect_zarr.py", ["-i", "intermediate_results/rfe_ghana_weekly_mm.zarr", "--skip-nan"],
                _("Checking the weekly totals"), 6, stdout=WEEKLY_INSPECT,
            ),
            call(9, "create_folder", {"path": "ghana_rainfall", "display": _("Making a folder for the map")},
                 "Created folder: `ghana_rainfall`.", 0),
            argv_call(
                10, "plot", "plot.py",
                ["-i", "intermediate_results/rfe_ghana_weekly_mm.zarr=OBS", "--spec", SPEC, "-o", MAP],
                _("Drawing the map"), 19,
                stdout="plot hash: bd3f77795905f4e7ac821167497a42d8933d1c4019ff0e8816c6240e6968243a\n"
                "data: not null (data[0] 2093/3036 finite)",
                stderr=f"Wrote: {MAP}",
            ),
            call(11, "display_image", {"path": MAP, "display": _("Showing the map")}, f"Showing `{MAP}`.", 0),
            _(MAP_EN),
        ]
    )

    accra_reply = "".join(
        [
            argv_call(
                12, "point_value", "point_value.py",
                ["-i", "intermediate_results/rfe_ghana_weekly_mm.zarr", "-o", "intermediate_results/accra_weekly_mm.zarr",
                 "--point", "5.6037,-0.1870,accra", "--max-distance", "0.15"],
                _("Reading the total at Accra"), 6,
                stderr="Wrote: intermediate_results/accra_weekly_mm.zarr (precip mm)",
            ),
            argv_call(
                13, "inspect_zarr", "inspect_zarr.py", ["-i", "intermediate_results/accra_weekly_mm.zarr"],
                _("Checking the value"), 5, stdout=ACCRA_INSPECT,
            ),
            _(ACCRA_EN),
        ]
    )

    return [
        ("user", _("Show me last week's rainfall totals in mm for Ghana as a map")),
        ("assistant", plan),
        ("user", _("go")),
        ("assistant", map_reply),
        ("user", _("How much fell in Accra?")),
        ("assistant", accra_reply),
    ]


# AI translations (claude-opus-5-5, 2026-12-01), not yet reviewed by a person. Skill output
# stays in English, as the skills write it.
TRANSLATIONS = {
    "fr": {
        "Last week's rainfall in Ghana": "Pluie de la semaine dernière au Ghana",
        "Show me last week's rainfall totals in mm for Ghana as a map": "Montre-moi sur une carte les cumuls de pluie de la semaine dernière au Ghana, en mm",
        "go": "vas-y",
        "How much fell in Accra?": "Combien est-il tombé à Accra ?",
        "Working out the dates for last week": "Calcul des dates de la semaine dernière",
        "Checking the dates and the latest RFE2 day": "Vérification des dates et du dernier jour RFE2",
        "Checking the latest day RFE2 has published": "Vérification du dernier jour publié par RFE2",
        "Finding Ghana's border": "Recherche de la frontière du Ghana",
        "Fetching RFE2 for Ghana": "Récupération de RFE2 pour le Ghana",
        "Fetching RFE2 daily rainfall for 23–29 November": "Récupération de la pluie quotidienne RFE2 du 23 au 29 novembre",
        "Clipping to Ghana's border": "Découpage selon la frontière du Ghana",
        "Grouping the days into one week": "Regroupement des jours en une semaine",
        "Turning the daily rate into a weekly total in mm": "Conversion du taux quotidien en total hebdomadaire en mm",
        "Checking the weekly totals": "Vérification des totaux hebdomadaires",
        "Making a folder for the map": "Création d'un dossier pour la carte",
        "Drawing the map": "Tracé de la carte",
        "Showing the map": "Affichage de la carte",
        "Reading the total at Accra": "Lecture du total à Accra",
        "Checking the value": "Vérification de la valeur",
        PLAN_EN: """
Voici mon plan :

- **Lieu :** le Ghana, découpé selon la frontière nationale
- **Données :** pluie quotidienne NOAA CPC RFE2, une estimation par satellite et pluviomètres sur une grille de 0,1°, cumulée en un total hebdomadaire en mm
- **Période :** la semaine dernière, du lundi 23 au dimanche 29 novembre 2026. RFE2 est publié jusqu'au 29 novembre, donc toute la semaine est couverte.
- **Affichage :** une carte du cumul de pluie de la semaine

Répondez **vas-y** pour le lancer, ou dites-moi ce qu'il faut changer.""",
        MAP_EN: """
Voici le cumul de pluie sur le Ghana pour la semaine dernière, du lundi 23 au dimanche 29 novembre 2026, d'après NOAA CPC RFE2.

- **Moyenne sur le Ghana :** 13,5 mm
- **Maille la plus arrosée :** 148 mm

Je n'ai pas regardé la carte elle-même, vérifiez donc qu'elle montre ce que vous attendiez. La carte se trouve dans le dossier **ghana_rainfall**, et les données sur lesquelles elle repose dans **intermediate_results**.""",
        ACCRA_EN: """
Rien. RFE2 indique **0 mm** du 23 au 29 novembre dans la maille qui couvre Accra, centrée sur 5,6°N, 0,2°O.

Cette maille mesure environ 11 km de côté et provient de données satellite et de pluviomètres, pas d'un pluviomètre en ville : une averse légère sur une partie d'Accra a donc pu passer inaperçue.""",
    },
    "es": {
        "Last week's rainfall in Ghana": "Lluvia de la semana pasada en Ghana",
        "Show me last week's rainfall totals in mm for Ghana as a map": "Muéstrame en un mapa la lluvia total de la semana pasada en Ghana, en mm",
        "go": "adelante",
        "How much fell in Accra?": "¿Cuánto llovió en Accra?",
        "Working out the dates for last week": "Calculando las fechas de la semana pasada",
        "Checking the dates and the latest RFE2 day": "Comprobando las fechas y el último día de RFE2",
        "Checking the latest day RFE2 has published": "Comprobando el último día publicado por RFE2",
        "Finding Ghana's border": "Buscando la frontera de Ghana",
        "Fetching RFE2 for Ghana": "Descargando RFE2 para Ghana",
        "Fetching RFE2 daily rainfall for 23–29 November": "Descargando la lluvia diaria de RFE2 del 23 al 29 de noviembre",
        "Clipping to Ghana's border": "Recortando a la frontera de Ghana",
        "Grouping the days into one week": "Agrupando los días en una semana",
        "Turning the daily rate into a weekly total in mm": "Convirtiendo la tasa diaria en un total semanal en mm",
        "Checking the weekly totals": "Comprobando los totales semanales",
        "Making a folder for the map": "Creando una carpeta para el mapa",
        "Drawing the map": "Dibujando el mapa",
        "Showing the map": "Mostrando el mapa",
        "Reading the total at Accra": "Leyendo el total en Accra",
        "Checking the value": "Comprobando el valor",
        PLAN_EN: """
Este es mi plan:

- **Lugar:** Ghana, recortado a la frontera nacional
- **Datos:** lluvia diaria de NOAA CPC RFE2, una estimación a partir de satélite y pluviómetros en una cuadrícula de 0,1°, sumada en un total semanal en mm
- **Periodo:** la semana pasada, del lunes 23 al domingo 29 de noviembre de 2026. RFE2 está publicado hasta el 29 de noviembre, así que la semana entera está incluida.
- **Vista:** un mapa de la lluvia total de la semana

Responde **adelante** para ejecutarlo o dime qué quieres cambiar.""",
        MAP_EN: """
Esta es la lluvia total sobre Ghana de la semana pasada, del lunes 23 al domingo 29 de noviembre de 2026, según NOAA CPC RFE2.

- **Media en Ghana:** 13,5 mm
- **Celda de la cuadrícula más lluviosa:** 148 mm

No he mirado el mapa, así que comprueba que muestra lo que esperabas. El mapa está en la carpeta **ghana_rainfall** y los datos en los que se basa, en **intermediate_results**.""",
        ACCRA_EN: """
Nada. RFE2 da **0 mm** del 23 al 29 de noviembre en la celda de la cuadrícula sobre Accra, centrada en 5,6°N, 0,2°O.

Esa celda mide unos 11 km de lado y se basa en datos de satélite y pluviómetros, no en un pluviómetro de la ciudad, así que podría no recoger un chubasco ligero en una parte de Accra.""",
    },
}

# 30 November 2026, 19:16 UTC, then a minute or so per message.
START = 1796066160


def build(_=lambda text: text):
    messages = {}
    conversation = turns(_)
    ids = [f"welcome-{i + 1}" for i in range(len(conversation))]
    for i, (role, content) in enumerate(conversation):
        message = {
            "id": ids[i],
            "parentId": ids[i - 1] if i else None,
            "childrenIds": [ids[i + 1]] if i + 1 < len(ids) else [],
            "role": role,
            "content": content,
            "timestamp": START + i * 75,
        }
        if role == "assistant":
            message.update({"done": True, "modelIdx": 0})
        messages[ids[i]] = message
    return {
        "title": _("Last week's rainfall in Ghana"),
        "history": {"currentId": ids[-1], "messages": messages},
    }


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    for lang, text in [("", None), *TRANSLATIONS.items()]:
        out = OUT.with_suffix(f".{lang}.json") if lang else OUT
        doc = build(text.__getitem__) if text else build()
        out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        print(f"Wrote {out}")
