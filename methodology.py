"""
methodology.py : the written methodology, datasets, limitations and references of TerraLens, in ONE place.
"""
from html import escape

DATASETS = [
    ("Landsat 4/5/7/8/9 Collection 2 Level 2", "LANDSAT/L*/C02/T1_L2", "30 m", "1984 - today", "Surface reflectance, all years"),
    ("Sentinel-2 SR Harmonized", "COPERNICUS/S2_SR_HARMONIZED", "10 m (bands used are resampled to the 30 m analysis grid)", "2017 - today", "Surface reflectance"),
    ("SRTM v3", "USGS/SRTMGL1_003", "30 m", "Feb 2000", "Elevation, slope"),
    ("MERIT Hydro v1.0.1", "MERIT/Hydro/v1_0_1", "about 90 m", "static", "Height above nearest drainage (HAND)"),
    ("JRC GHSL P2023A", "JRC/GHSL/P2023A/GHS_BUILT_S, GHS_POP", "100 m", "1975 - 2030 (5-year steps)", "Built-up surface and population"),
    ("Sentinel-5P TROPOMI", "COPERNICUS/S5P/OFFL/L3_*", "about 1 km", "2018 - today", "NO2 and aerosol index maps"),
    ("CAMS global composition via Open-Meteo", "air-quality-api.open-meteo.com", "about 45 km", "Aug 2022 - today", "Modelled AQI and pollutants"),
    ("OpenStreetMap via Overpass", "overpass-api.de and mirrors", "vector", "history by date query", "Schools, hospitals and other places"),
    ("JRC Global Surface Water (validation)", "JRC/GSW1_4/YearlyHistory", "30 m", "1984 - 2021", "Water reference"),
    ("ESA WorldCover v100 / v200 (validation)", "ESA/WorldCover/v100, v200", "10 m", "2020 / 2021", "Vegetation and built-up reference"),
    ("MODIS MOD13A1 v061 (validation)", "MODIS/061/MOD13A1", "500 m", "2000 - today", "Independent NDVI"),
    ("GLIMS glacier outlines (validation)", "GLIMS/20230607", "vector", "various dates", "Glacier reference"),
    ("Global Flood Database (validation)", "GLOBAL_FLOOD_DB/MODIS_EVENTS/V1", "250 m", "2000 - 2018", "Historical flood extents"),
    ("OpenAQ (validation, optional)", "api.openaq.org", "stations", "varies", "Ground PM2.5 monitors"),
]

TOOLS = {
    "timelapse": ("Timelapse",
                  "Cloud-masked median composites of all scenes of a season, one frame per year, joined into a video. "
                  "Each frame states the satellite and resolution used."),
    "change": ("Change detection",
               "Vegetation: NDVI = (NIR - Red) / (NIR + Red); classes and change classes use fixed thresholds. "
               "Water: MNDWI = (Green - SWIR1) / (Green + SWIR1) above a threshold, NIR and slope filters remove snow, "
               "shadow and steep terrain. Urban: JRC GHSL built-up surface and population. "
               "Percentages use the VALID (cloud-free in both years) area as denominator, accompanied by an observation-confidence map."),
    "hazard": ("Glacier, river and dam hazard",
               "Glacier: NDSI = (Green - SWIR1) / (Green + SWIR1) with a NIR filter on late-summer (Aug-Oct) composites; "
               "area per 250 m elevation band from SRTM. Melt exposure: ice split into elevation quartiles (exploratory). "
               "Flood exposure: height above nearest drainage (MERIT Hydro HAND) compared with a user-chosen water rise."),
    "air": ("Air quality",
            "CAMS modelled concentrations (Open-Meteo). Daily AQI follows the US EPA method (highest pollutant sub-index "
            "using the correct averaging time). Sentinel-5P maps show column pollution for 2018 onward."),
    "places": ("Places", "OpenStreetMap features inside the study area, compared between two dates using the "
                         "Overpass 'attic' date query."),
    "validate": ("Scientific validation",
                 "Maps are compared pixel by pixel with independent reference datasets. Reported: confusion matrix, "
                 "overall accuracy with 95% confidence margin, producer's and user's accuracy and F1 for classes; "
                 "MAE, RMSE, bias and r for continuous values. Nothing is estimated: when no reference exists the report says so."),
}

MASKING = ("Cloud, cloud shadow, cirrus and fill pixels are removed for every analysis. Snow is removed for vegetation and "
           "water (it is a false signal there) but kept for glacier work (it is the signal). Landsat uses the QA_PIXEL bits; "
           "Sentinel-2 uses the Scene Classification (SCL) band. Scenes above 40 % cloud cover are excluded first. "
           "Confidence maps count the minimum clear observations per pixel across both comparison years (0 = gap, 1-2 = sparse, 3+ = high).")

LIMITATIONS = {
    "general": [
        "Results are screening-level products from public satellite data, not surveyed measurements.",
        "Landsat (30 m) and Sentinel-2 (10 m) are different sensors. TerraLens reports statistics at 30 m for both, but "
        "a change between a Landsat year and a Sentinel-2 year can partly be a sensor change. 'Landsat only' mode avoids this.",
        "No cross-sensor harmonisation (e.g. Landsat 7 to 8 band adjustment) is applied.",
        "Landsat 7 after May 2003 has scan-line gaps, so its composites have less coverage.",
    ],
    "ndvi": ["NDVI falls with drought, harvest, haze, snow, water or new buildings, not only with 'vegetation loss'.",
             "NDVI saturates over dense canopy, so small changes there are under-detected."],
    "water": ["Water area is a proxy for water level. Frozen, turbid, shadowed or vegetated water can be missed.",
              "The shoreline elevation comes from the 2000 SRTM surface and is an estimate only."],
    "urban": ["GHSL is a modelled product (100 m, 5-year steps, interpolated between steps). Values after 2020 are projections.",
              "Population is a spatial model of census data, not a count."],
    "glacier": ["A spectral snow index cannot separate glacier ice from seasonal snow reliably, and misses dark debris-covered ice, "
                "so glacier area is usually underestimated and sometimes overestimated.",
                "Clouds and snow have similar brightness: the cloud mask may remove real snow, or let thin cloud through.",
                "Ice speed (velocity) is not measured; 'retreating' or 'advancing' is inferred from area and the elevation of the ice front."],
    "melt": ["Melt zones are elevation quartiles of the mapped ice. Elevation alone cannot establish real melt risk: aspect, debris "
             "cover, climate and ice thickness matter. Treat it as exploratory."],
    "lakes": ["Small and ice-covered lakes can be missed. Lake growth beside melting ice is a warning sign, not a hazard assessment."],
    "flood": ["The zones are flood EXPOSURE SCREENING from terrain (height above nearest drainage). They are NOT flood probabilities, "
              "depths or forecasts, and they ignore rainfall, discharge, dam operation, levees and drainage.",
              "MERIT Hydro is about 90 m and its vertical error is several metres in flat or forested terrain, which is the same size as "
              "typical water-rise scenarios. A cell can be wrongly placed one class up or down.",
              "The water rise is a user assumption. Different values give different zones; try several."],
    "air": ["CAMS is a model with about 45 km cells. It describes the regional air, not the street you stand in.",
            "AQI here is calculated from modelled pollutants; it is not an official reading from a monitoring network.",
            "Satellite NO2 / aerosol maps are whole-column amounts, not ground concentrations, and cannot be converted to AQI."],
    "places": ["OpenStreetMap is edited by volunteers. 'New' may be better mapping rather than new construction.",
               "Public Overpass servers are sometimes busy; a failure does not mean there are no places."],
}

REFERENCES = [
    "Rouse, J.W. et al. (1974). Monitoring vegetation systems in the Great Plains with ERTS. NASA SP-351.",
    "Xu, H. (2006). Modification of normalised difference water index (NDWI) to enhance open water features. Int. J. Remote Sensing 27(14), 3025-3033.",
    "Hall, D.K., Riggs, G.A., Salomonson, V.V. (1995). Development of methods for mapping global snow cover using MODIS data. Remote Sensing of Environment 54(2), 127-140.",
    "Zhu, Z., Woodcock, C.E. (2012). Object-based cloud and cloud shadow detection in Landsat imagery. Remote Sensing of Environment 118, 83-94.",
    "Roy, D.P. et al. (2016). Characterization of Landsat-7 to Landsat-8 reflective wavelength and NDVI continuity. Remote Sensing of Environment 185, 57-70.",
    "Pekel, J.-F. et al. (2016). High-resolution mapping of global surface water and its long-term changes. Nature 540, 418-422.",
    "Yamazaki, D. et al. (2019). MERIT Hydro: a high-resolution global hydrography map. Water Resources Research 55, 5053-5073.",
    "Nobre, A.D. et al. (2011). Height Above the Nearest Drainage - a hydrologically relevant new terrain model. Journal of Hydrology 404, 13-29.",
    "Pesaresi, M. et al. (2024). Advances on the Global Human Settlement Layer by joint assessment of Earth Observation and population survey data. Int. J. Digital Earth 17(1).",
    "Zanaga, D. et al. (2021). ESA WorldCover 10 m 2020 v100. doi:10.5281/zenodo.5571936. Zanaga, D. et al. (2022). ESA WorldCover 10 m 2021 v200. doi:10.5281/zenodo.7254221.",
    "Tellman, B. et al. (2021). Satellite imaging reveals increased proportion of population exposed to floods. Nature 596, 80-86.",
    "Raup, B. et al. (2007). The GLIMS geospatial glacier database. Global and Planetary Change 56, 101-110.",
    "Inness, A. et al. (2019). The CAMS reanalysis of atmospheric composition. Atmospheric Chemistry and Physics 19, 3515-3556.",
    "Veefkind, J.P. et al. (2012). TROPOMI on the ESA Sentinel-5 Precursor. Remote Sensing of Environment 120, 70-83.",
    "Olofsson, P. et al. (2014). Good practices for estimating area and assessing accuracy of land change. Remote Sensing of Environment 148, 42-57.",
    "US EPA (2024). Technical Assistance Document for the Reporting of Daily Air Quality - the Air Quality Index (AQI).",
]

SECTION_LIMITS = {"ndvi": ["ndvi"], "water": ["water"], "extent": ["water"], "urban": ["urban"], "glacier": ["glacier"],
                  "melt": ["melt"], "lakes": ["lakes"], "flood": ["flood"], "aqi": ["air"], "sat": ["air"], "places": ["places"]}


def limits_for(section_id):
    key = section_id.split("_")[0]
    out = []
    for k in SECTION_LIMITS.get(key, []):
        out += LIMITATIONS.get(k, [])
    return out


def about_html():
    def ul(items):
        return "<ul>" + "".join(f"<li>{escape(i)}</li>" for i in items) + "</ul>"
    parts = ["<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
             "<title>About TerraLens and methodology</title><style>"
             ":root{--bg:#fff;--fg:#1c2530;--mut:#5b6775;--line:#dde3ea;--acc:#0f766e}"
             "@media (prefers-color-scheme:dark){:root{--bg:#10161c;--fg:#e6ebf0;--mut:#9aa7b4;--line:#2a343e;--acc:#5eead4}}"
             "body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,Segoe UI,Arial,sans-serif}"
             "main{max-width:880px;margin:0 auto;padding:24px 18px 60px}h1,h2{line-height:1.25}h2{margin-top:2em;border-bottom:1px solid var(--line);padding-bottom:.2em}"
             "table{border-collapse:collapse;width:100%;font-size:14px;display:block;overflow-x:auto}td,th{border:1px solid var(--line);padding:6px 8px;text-align:left}"
             "a{color:var(--acc)}small,.mut{color:var(--mut)}</style></head><body><main>"
             "<p><a href='/'>&larr; Back to TerraLens</a></p><h1>About TerraLens Pro</h1>"
             "<p>TerraLens is an Earth-change explorer built on Google Earth Engine and open data. It maps vegetation, water, "
             "built-up land, glaciers, flood exposure, air quality and places, and reports observation confidence alongside independent validation.</p>"
             "<p class='mut'>Read the limitations before you rely on a number: these are screening-level results.</p>"]
    parts.append("<h2>Methods</h2>")
    for t, (title, text) in TOOLS.items():
        parts.append(f"<h3>{escape(title)}</h3><p>{escape(text)}</p>")
    parts.append(f"<h3>Image masking and observation confidence</h3><p>{escape(MASKING)}</p>")
    parts.append("<h2>Datasets</h2><table><tr><th>Dataset</th><th>Earth Engine / service id</th><th>Resolution</th><th>Period</th><th>Used for</th></tr>")
    for row in DATASETS:
        parts.append("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in row) + "</tr>")
    parts.append("</table><h2>Limitations</h2>")
    for k, items in LIMITATIONS.items():
        parts.append(f"<h3>{escape(k.capitalize())}</h3>{ul(items)}")
    parts.append(f"<h2>References</h2>{ul(REFERENCES)}</main></body></html>")
    return "".join(parts)
