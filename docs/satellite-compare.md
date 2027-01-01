# Compare a place with satellite images

On the map, "Satellite image" (or the same link in a port's panel) shows a place from space, with a ring where AIS puts
each tanker **at the moment of the image**. Code: `backend/app/services/area_satellite.py`,
`frontend/src/components/satellite-compare/`. API: `/api/satellite/area/passes`, `/image`, `/ships`.

## Method

| | |
|---|---|
| Passes | the public Copernicus catalogue, last 30 days: Sentinel-1 radar (also at night and through cloud) and Sentinel-2 photos |
| Area | 10 x 10 km around the chosen place, rounded to 0.01 degree so that close choices share one stored image |
| Ships | the shared tanker rule, each ship once, impossible jumps removed, reports up to 3 hours before and after the image |
| Place of a ship | on the straight line between the last report before and the first after the image, by time |
| Lying still | both reports within 300 m of each other |
| Moving | further apart: the ring is an estimate, and the line between the reports is drawn |
| Heard only before or only after | the ring is at that one report; the ship may have sailed since |

## How well it fits

Measured on 1 January 2027 on three radar images (Malta, 29 December; the North Sea, 30 December; Bangka, 28 December),
18 tankers with a report before and after the image. Distance from the place by AIS to the nearest bright echo:

| | Ships | Distance |
|---|---|---|
| Lying still | 15 | 3 to 24 m, about one pixel (20 m) |
| Moving | 3 | 440 to 910 m |

The nearest echo is not proven to be that ship. As a check, places shifted by about 1.4 km were mostly 110 to 1,700 m from an
echo; 2 of them met another ship by chance. Photos were not measured.

## Limits

- We follow only tankers, so a ship without a ring is usually another kind of ship. It is no proof of a dark ship.
- No rings can mean that we hear nothing there: at Ras Tanura we had no report around five of five passes.
- A moving ship can appear some hundred metres off on radar, because its speed shifts the echo.
- The cloud figure is for the whole 100 km tile, not for the place.
- The catalogue can list a pass without an image of the place; the page then says so.

## Quota

Searching is free. Making an image uses the Copernicus quota that the Hormuz ship detector needs too, so this page makes at most
40 new images per UTC day and 1,000 per month, for all users together (`app/services/satellite_image_limit.py`, counted in
`satellite_image_days`). Images are stored on disk, and opening a stored one is free. The older radar tiles, popups and
ship-to-ship images are not in this limit.

A blank image of a pass from the last 7 days is not stored, as Copernicus can list a pass before it has the image. We ask again
after 6 hours at the earliest.
