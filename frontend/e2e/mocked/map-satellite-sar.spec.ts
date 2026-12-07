import { test, expect } from '@playwright/test';

const TINY_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
  'base64'
);

const SCENE_DEC_03 = 'S1D_IW_GRDH_20261203T020639_TEST';
const SCENE_NOV_29 = 'S1C_IW_GRDH_20261129T142420_TEST';

const MOCK_SCENES = [
  {
    scene_id: SCENE_DEC_03,
    satellite: 'S1D',
    chokepoint_name: 'Strait of Hormuz',
    acquired_at: '2026-12-03T02:06:39Z',
    status: 'processed',
    detections_count: 2,
    dark_detections_count: 1,
    processed_at: '2026-12-03T07:25:31Z',
  },
  {
    scene_id: SCENE_NOV_29,
    satellite: 'S1C',
    chokepoint_name: 'Strait of Hormuz',
    acquired_at: '2026-11-29T14:24:20Z',
    status: 'processed',
    detections_count: 1,
    dark_detections_count: 1,
    processed_at: '2026-11-29T18:00:00Z',
  },
];

const DETECTIONS_BY_SCENE: Record<string, any[]> = {
  [SCENE_DEC_03]: [
    {
      id: '00000000-0000-4000-8000-000000000001',
      source: 'copernicus_s1',
      scene_id: SCENE_DEC_03,
      detected_at: '2026-12-03T02:06:39Z',
      latitude: 26.25,
      longitude: 56.35,
      chokepoint_name: 'Strait of Hormuz',
      estimated_length_m: 240,
      radar_strength_db: -4.2,
      confidence: 0.92,
      is_dark: true,
      matched_mmsi: null,
      matched_vessel_name: null,
      match_distance_km: null,
      detection_count: 1,
    },
    {
      id: '00000000-0000-4000-8000-000000000003',
      source: 'copernicus_s1',
      scene_id: SCENE_DEC_03,
      detected_at: '2026-12-03T02:06:39Z',
      latitude: 25.85,
      longitude: 56.85,
      chokepoint_name: 'Strait of Hormuz',
      estimated_length_m: 270,
      radar_strength_db: -3.1,
      confidence: 0.95,
      is_dark: false,
      matched_mmsi: 636019822,
      matched_vessel_name: 'TEST TANKER',
      match_distance_km: 0.4,
      detection_count: 1,
    },
  ],
  [SCENE_NOV_29]: [
    {
      id: '00000000-0000-4000-8000-000000000002',
      source: 'copernicus_s1',
      scene_id: SCENE_NOV_29,
      detected_at: '2026-11-29T14:24:20Z',
      latitude: 26.05,
      longitude: 55.94,
      chokepoint_name: 'Strait of Hormuz',
      estimated_length_m: 210,
      radar_strength_db: -5.4,
      confidence: 0.89,
      is_dark: true,
      matched_mmsi: null,
      matched_vessel_name: null,
      match_distance_km: null,
      detection_count: 1,
    },
  ],
};

test.describe('Map Satellite SAR Layer', () => {
  test('renders pass date picker, raw SAR overlay, scene-filtered markers, popup in popupPane, and toggles cleanly', async ({ page }) => {
    await page.route('**/api/vessels*', (route) => route.fulfill({ json: { vessels: [] } }));
    await page.route('**/api/ports*', (route) => route.fulfill({ json: { ports: [] } }));
    await page.route('**/api/chokepoints*', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/alerts/sts-events*', (route) => route.fulfill({ json: [] }));

    await page.route('**/api/satellite/scenes*', (route) => route.fulfill({ json: MOCK_SCENES }));
    await page.route('**/api/satellite/detections*', (route) => {
      const url = new URL(route.request().url());
      const sceneId = url.searchParams.get('scene_id');
      const detections = sceneId && DETECTIONS_BY_SCENE[sceneId]
        ? DETECTIONS_BY_SCENE[sceneId]
        : Object.values(DETECTIONS_BY_SCENE).flat();
      const darkTotal = detections.filter((d) => d.is_dark).length;
      return route.fulfill({
        json: {
          detections,
          total: detections.length,
          dark_total: darkTotal,
          matched_total: detections.length - darkTotal,
        },
      });
    });
    await page.route('**/api/satellite/overlay*', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'image/png',
        body: TINY_PNG,
      })
    );
    await page.route('**/api/satellite/tile/**', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'image/png',
        body: TINY_PNG,
      })
    );
    await page.route('**/api/satellite/chip*', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'image/png',
        body: TINY_PNG,
      })
    );

    await page.goto('/map');
    await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });

    // Pass picker renders and defaults to latest processed scene with detections
    const passBar = page.getByTestId('sar-pass-bar');
    await expect(passBar).toBeVisible();
    const sceneSelect = page.getByTestId('sar-scene-select');
    await expect(sceneSelect).toHaveValue(SCENE_DEC_03);

    // Raw SAR ImageOverlay renders with selected scene_id in src
    const overlayImg = page.locator('img.leaflet-image-layer');
    await expect(overlayImg).toHaveCount(1);
    await expect(overlayImg).toHaveAttribute('src', new RegExp(SCENE_DEC_03));

    // Scene-filtered markers and counts render
    await expect(page.locator('.sar-marker-icon')).toHaveCount(2);
    const sarButton = page.locator('button.map-layer-btn[title*="Sentinel-1"]');
    await expect(sarButton).toContainText('1 dark / 2');

    // Legend renders SAR entries
    const legend = page.getByTestId('map-legend');
    await expect(legend).toContainText('SAR Dark (No AIS)');
    await expect(legend).toContainText('SAR AIS-Matched');

    // Clicking a SAR marker opens popup inside .leaflet-popup-pane (above markers) with zoomed radar chip
    await page.locator('.sar-marker-icon').first().click({ force: true });
    const popup = page.locator('.leaflet-popup-pane .leaflet-popup');
    await expect(popup).toBeVisible();
    await expect(popup).toContainText('ESA Sentinel-1 SAR');
    await expect(popup.locator('img[alt="Zoomed Sentinel-1 SAR radar chip"]')).toBeVisible();

    // Switching the pass dropdown updates markers and overlay image src
    await sceneSelect.selectOption(SCENE_NOV_29);
    await expect(page.locator('.sar-marker-icon')).toHaveCount(1);
    await expect(overlayImg).toHaveAttribute('src', new RegExp(SCENE_NOV_29));
    await expect(sarButton).toContainText('1 dark / 1');

    // Toggling Radar overlay button hides/restores ImageOverlay while keeping markers
    const overlayToggle = page.getByTestId('sar-overlay-toggle');
    await overlayToggle.click();
    await expect(overlayImg).toHaveCount(0);
    await expect(page.locator('.sar-marker-icon')).toHaveCount(1);
    await overlayToggle.click();
    await expect(overlayImg).toHaveCount(1);

    // Toggling main Satellite SAR button hides markers, overlay, and pass bar
    await sarButton.click();
    await expect(page.locator('.sar-marker-icon')).toHaveCount(0);
    await expect(overlayImg).toHaveCount(0);
    await expect(passBar).toBeHidden();

    // Toggling back on restores everything
    await sarButton.click();
    await expect(passBar).toBeVisible();
    await expect(page.locator('.sar-marker-icon')).toHaveCount(1);
    await expect(overlayImg).toHaveCount(1);
  });
});
