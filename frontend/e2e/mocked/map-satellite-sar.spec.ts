import { test, expect } from '@playwright/test';

const MOCK_SAR_DETECTIONS = [
  {
    id: '00000000-0000-4000-8000-000000000001',
    source: 'copernicus_s1',
    scene_id: 'S1D_TEST_SCENE',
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
    id: '00000000-0000-4000-8000-000000000002',
    source: 'copernicus_s1',
    scene_id: 'S1D_TEST_SCENE',
    detected_at: '2026-12-03T02:06:39Z',
    latitude: 26.18,
    longitude: 56.45,
    chokepoint_name: 'Strait of Hormuz',
    estimated_length_m: 190,
    radar_strength_db: -5.8,
    confidence: 0.88,
    is_dark: true,
    matched_mmsi: null,
    matched_vessel_name: null,
    match_distance_km: null,
    detection_count: 1,
  },
  {
    id: '00000000-0000-4000-8000-000000000003',
    source: 'copernicus_s1',
    scene_id: 'S1D_TEST_SCENE',
    detected_at: '2026-12-03T02:06:39Z',
    latitude: 26.05,
    longitude: 56.55,
    chokepoint_name: 'Strait of Hormuz',
    estimated_length_m: 270,
    radar_strength_db: -3.1,
    confidence: 0.95,
    is_dark: false,
    matched_mmsi: 636019822,
    matched_vessel_name: 'TEST TANKER',
    match_distance_km: 1.4,
    detection_count: 1,
  },
];

test.describe('Map Satellite SAR Layer', () => {
  test('fetches and renders Sentinel-1 SAR dark & matched detections and toggles visibility', async ({ page }) => {
    await page.route('**/api/vessels*', (route) => route.fulfill({ json: { vessels: [] } }));
    await page.route('**/api/ports*', (route) => route.fulfill({ json: { ports: [] } }));
    await page.route('**/api/chokepoints*', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/alerts/sts-events*', (route) => route.fulfill({ json: [] }));
    await page.route('**/api/satellite/detections*', (route) =>
      route.fulfill({
        json: {
          detections: MOCK_SAR_DETECTIONS,
          total: 3,
          dark_total: 2,
          matched_total: 1,
        },
      })
    );

    await page.goto('/map');
    await expect(page.locator('.leaflet-container')).toBeVisible({ timeout: 15000 });

    // Markers render on the map
    await expect(page.locator('.sar-marker-icon')).toHaveCount(3);

    // Layer button and legend reflect live dark/matched counts
    const sarButton = page.locator('button[title*="Sentinel-1"]');
    await expect(sarButton).toContainText('2 dark / 3');

    const legend = page.getByTestId('map-legend');
    await expect(legend).toContainText('SAR Dark (No AIS)');
    await expect(legend).toContainText('SAR AIS-Matched');

    // Toggling SAR off removes markers from the map
    await sarButton.click();
    await expect(page.locator('.sar-marker-icon')).toHaveCount(0);

    // Toggling SAR back on restores markers
    await sarButton.click();
    await expect(page.locator('.sar-marker-icon')).toHaveCount(3);
  });
});
