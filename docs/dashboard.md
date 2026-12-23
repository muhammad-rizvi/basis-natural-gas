# Open the dashboard

```bash
streamlit run dashboard/app.py
```

It opens at http://localhost:8501. Press Control-C in the terminal to stop it. It reads the gold tables on every page load, so after building new tables, refresh the page. The Forecast tab needs `python -m basis.forecast` first.

| Tab | Shows |
|---|---|
| This week | Lower 48 level, gap to the 5-year average, net change and price, then every region |
| Storage | One region's past 52 weeks against last year and the 5-year range (Bcf) |
| Weather | Weekly net change (Bcf) with heating and cooling degree days (°F) |
| Forecast | The next report's forecast, past forecasts against what happened, and the average miss (Bcf) |
| Price | Henry Hub weekly average ($/MMBtu) against the storage surplus or deficit (Bcf), one dot per week since 2015 |

- **Each number belongs to the week on the page.** Storage can come out a day before the weather for the same week. The cards then show the new storage week, and the Weather and Price tabs stay on the week before. If a week's price is not out, its card says so instead of showing an older price.
- **"This year" is the past 52 weeks,** not January to December, so the chart is never nearly empty in January.
- **Bcf and degree days share one axis.** With two axes, either one could be stretched until the lines seem to match.
- **A warning appears** when a newer storage report is out and has not been downloaded.

Screenshots of the data downloaded on December 22, 2026:

![This week tab: four cards for the Lower 48 and a table of every region](screenshots/this_week.png)

![Storage tab: South Central storage against last year and the 5-year range](screenshots/storage.png)

![Weather tab: weekly net change as bars with degree days as lines](screenshots/weather.png)

![Forecast tab: next week's forecast, past forecasts against actual changes, and scores](screenshots/forecast.png)

![Price tab: Henry Hub price against the storage surplus or deficit](screenshots/price.png)

`src/basis/charts.py` prepares the numbers and charts, and `dashboard/app.py` arranges them on the page.

Weather data by [Open-Meteo](https://open-meteo.com), based on ERA5, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Degree days are computed from it.
