import type {
  VesselListResponse,
  Vessel,
  TrailResponse,
  CargoEvent,
  PortListResponse,
  Port,
  AISGap,
  STSEvent,
  Chokepoint,
  ChokepointHistory,
  ChokepointReplay,
  EstimatedRoutesResponse,
  ChokepointTraffic,
  DashboardStats,
  FlowDataPoint,
  VolumeOverTime,
  TopRoute,
  FleetStatus,
  IngestionDataPoint,
  VesselScheduleDetail,
  GlobalScheduleSummary,
  PortDelayStat,
  DelayedVesselListResponse,
  PortCongestionItem,
  PortHistoryResponse,
  PortVesselsResponse,
  STSJourney,
  VesselJourney,
  AlertRule,
  NewAlertRule,
  TriggeredAlert,
  CargoCoverageResponse,
  CrudeExportCheck,
} from "./types";

import { getApiUrl } from "./config";

async function fetchJSON<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${getApiUrl()}${path}`, { cache: "no-store", signal });
  if (!res.ok) throw new Error(`API error ${res.status}: ${path}`);
  return res.json();
}

// ─── Vessels ────────────────────────────────────────────────────────────────

export const getVessels = (params?: {
  limit?: number;
  offset?: number;
  search?: string;
  status?: string;
  schedule_status?: string;
}) => {
  const q = new URLSearchParams();
  if (params?.limit) q.set("limit", String(params.limit));
  if (params?.offset) q.set("offset", String(params.offset));
  if (params?.search) q.set("search", params.search);
  if (params?.status) q.set("status", params.status);
  if (params?.schedule_status) q.set("schedule_status", params.schedule_status);
  return fetchJSON<VesselListResponse>(`/api/vessels?${q}`);
};

export const getVessel = (mmsi: number) =>
  fetchJSON<Vessel>(`/api/vessels/${mmsi}`);

export const getVesselTrail = (mmsi: number, hours = 24) =>
  fetchJSON<TrailResponse>(`/api/vessels/${mmsi}/trail?hours=${hours}`);

export const getVesselSchedule = (mmsi: number) =>
  fetchJSON<VesselScheduleDetail>(`/api/vessels/${mmsi}/schedule`);

export const getVesselCargoEvents = (mmsi: number) =>
  fetchJSON<CargoEvent[]>(`/api/vessels/${mmsi}/cargo-events`);

// ─── Schedules & Global Delays ──────────────────────────────────────────────

export const getGlobalScheduleSummary = (params?: { hours?: number; cargo_status?: string }) => {
  const q = new URLSearchParams();
  if (params?.hours) q.set("hours", String(params.hours));
  if (params?.cargo_status) q.set("cargo_status", params.cargo_status);
  return fetchJSON<GlobalScheduleSummary>(`/api/schedules/summary?${q}`);
};

export const getDelayedPorts = (params?: { hours?: number; region?: string; limit?: number }) => {
  const q = new URLSearchParams();
  if (params?.hours) q.set("hours", String(params.hours));
  if (params?.region) q.set("region", params.region);
  if (params?.limit) q.set("limit", String(params.limit));
  return fetchJSON<PortDelayStat[]>(`/api/schedules/ports?${q}`);
};

export const getScheduledVessels = (params?: {
  hours?: number;
  status?: string;
  region?: string;
  locode?: string;
  cargo_status?: string;
  limit?: number;
  offset?: number;
}) => {
  const q = new URLSearchParams();
  if (params?.hours) q.set("hours", String(params.hours));
  if (params?.status) q.set("status", params.status);
  if (params?.region) q.set("region", params.region);
  if (params?.locode) q.set("locode", params.locode);
  if (params?.cargo_status) q.set("cargo_status", params.cargo_status);
  if (params?.limit) q.set("limit", String(params.limit));
  if (params?.offset) q.set("offset", String(params.offset));
  return fetchJSON<DelayedVesselListResponse>(`/api/schedules/vessels?${q}`);
};

// ─── Ports ──────────────────────────────────────────────────────────────────

export const getPorts = (params?: { limit?: number; region?: string; search?: string }) => {
  const q = new URLSearchParams();
  if (params?.limit) q.set("limit", String(params.limit));
  if (params?.region) q.set("region", params.region);
  if (params?.search) q.set("search", params.search);
  return fetchJSON<PortListResponse>(`/api/ports?${q}`);
};

export const getPort = (id: number) =>
  fetchJSON<Port>(`/api/ports/${id}`);

export const getPortActivity = (id: number, days = 7) =>
  fetchJSON<CargoEvent[]>(`/api/ports/${id}/activity?days=${days}`);

export const getPortCongestion = (params?: { limit?: number; region?: string; search?: string }) => {
  const q = new URLSearchParams();
  if (params?.limit) q.set("limit", String(params.limit));
  if (params?.region) q.set("region", params.region);
  if (params?.search) q.set("search", params.search);
  const qs = q.toString();
  return fetchJSON<PortCongestionItem[]>(`/api/ports/congestion${qs ? `?${qs}` : ""}`);
};

export const getPortsSummary = (days = 14) =>
  fetchJSON<import("./types").PortsSummaryResponse>(`/api/ports/summary?days=${days}`);

export const getPortHistory = (id: number, days = 30) =>
  fetchJSON<PortHistoryResponse>(`/api/ports/${id}/history?days=${days}`);

export const getPortVolumes = (id: number, days = 30) =>
  fetchJSON<import("./types").PortVolumesResponse>(`/api/ports/${id}/volumes?days=${days}`);

export const getOilOnWater = (days = 30) =>
  fetchJSON<import("./types").OilOnWaterResponse>(`/api/analytics/oil-on-water?days=${days}`);
export const getBarrelsMoved = (days = 30) =>
  fetchJSON<import("./types").OilFlowResponse>(`/api/analytics/oil-flow?days=${days}`);

export const getPortsTrends = (days = 30) =>
  fetchJSON<import("./types").PortTrendsResponse>(`/api/ports/trends?days=${days}`);

export const getVesselJourney = (mmsi: number, days: number) =>
  fetchJSON<VesselJourney>(`/api/vessels/${mmsi}/journey?days=${days}`);

export const getSTSJourney = (eventId: string, days: number) =>
  fetchJSON<STSJourney>(`/api/alerts/sts-events/${eventId}/journey?days=${days}`);

export const getVesselVoyageProfile = (mmsi: number, hours = 168) =>
  fetchJSON<import("./types").VoyageProfileResponse>(`/api/vessels/${mmsi}/voyage-profile?hours=${hours}`);

export const getPortVessels = (id: number, limit = 100) =>
  fetchJSON<PortVesselsResponse>(`/api/ports/${id}/vessels?limit=${limit}`);

// ─── Alerts ─────────────────────────────────────────────────────────────────

export const getDarkFleet = (status?: string) => {
  const q = status ? `?status=${status}` : "";
  return fetchJSON<AISGap[]>(`/api/alerts/dark-fleet${q}`);
};

export const getSTSEvents = (status?: string) => {
  const q = status ? `?status=${status}` : "";
  return fetchJSON<STSEvent[]>(`/api/alerts/sts-events${q}`);
};

export const getChokepoints = () =>
  fetchJSON<Chokepoint[]>(`/api/alerts/chokepoints`);

export const getChokepointTraffic = () => fetchJSON<ChokepointTraffic[]>(`/api/chokepoints/traffic`);

export const getChokepointHistory = (chokepointId: number, days = 90) =>
  fetchJSON<ChokepointHistory>(`/api/chokepoints/${chokepointId}/history?days=${days}`);

/** Without a day: the last 24 hours. */
export const getChokepointReplay = (chokepointId: number, day: string | null) =>
  fetchJSON<ChokepointReplay>(`/api/chokepoints/${chokepointId}/replay${day ? `?day=${encodeURIComponent(day)}` : ""}`);

/** Likely sea routes while ships were not heard. It works out an answer and stores nothing. */
export const getEstimatedRoutes = async (
  legs: { from_lat: number; from_lon: number; to_lat: number; to_lon: number; hours: number }[]
): Promise<EstimatedRoutesResponse> => {
  const res = await fetch(`${getApiUrl()}/api/vessels/estimated-routes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ legs }),
  });
  if (!res.ok) throw new Error(`API error ${res.status}: estimated routes`);
  return res.json();
};

// ─── Analytics ──────────────────────────────────────────────────────────────

export const getDashboard = () =>
  fetchJSON<DashboardStats>(`/api/analytics/dashboard`);

export const getOilFlow = (days = 30) =>
  fetchJSON<FlowDataPoint[]>(`/api/analytics/flow?days=${days}`);

export const getVolumeOverTime = (days = 30) =>
  fetchJSON<VolumeOverTime[]>(`/api/analytics/volume?days=${days}`);

export const getTopRoutes = (limit = 20) =>
  fetchJSON<TopRoute[]>(`/api/analytics/top-routes?limit=${limit}`);

export const getFleetStatus = () =>
  fetchJSON<FleetStatus>(`/api/analytics/fleet-status`);

export const getIngestionData = (hours = 24) =>
  fetchJSON<IngestionDataPoint[]>(`/api/analytics/ingestion?hours=${hours}`);

export const getPositionSources = (hours = 24) =>
  fetchJSON<import("./types").PositionSourceStat[]>(`/api/analytics/position-sources?hours=${hours}`);

// ─── Satellite SAR Detections ───────────────────────────────────────────────

export const getSatelliteDetections = (params?: {
  hours?: number;
  source?: string;
  chokepoint?: string;
  scene_id?: string;
  dark_only?: boolean;
  limit?: number;
}) => {
  const q = new URLSearchParams();
  if (params?.hours) q.set("hours", String(params.hours));
  if (params?.source) q.set("source", params.source);
  if (params?.chokepoint) q.set("chokepoint", params.chokepoint);
  if (params?.scene_id) q.set("scene_id", params.scene_id);
  if (params?.dark_only) q.set("dark_only", "true");
  if (params?.limit) q.set("limit", String(params.limit));
  return fetchJSON<import("./types").SatelliteDetectionListResponse>(`/api/satellite/detections?${q}`);
};

export const getSatelliteScenes = (chokepoint = "Strait of Hormuz", limit = 20, status?: string) => {
  const q = new URLSearchParams({
    chokepoint,
    limit: String(limit),
  });
  if (status) q.set("status", status);
  return fetchJSON<import("./types").SatelliteScene[]>(`/api/satellite/scenes?${q}`);
};

export const getSatelliteOverlayUrl = (sceneId: string) =>
  `${getApiUrl()}/api/satellite/overlay?scene_id=${encodeURIComponent(sceneId)}`;

export const getSatelliteTileUrlTemplate = (sceneId: string) =>
  `${getApiUrl()}/api/satellite/tile/{z}/{x}/{y}.png?scene_id=${encodeURIComponent(sceneId)}`;

export const getSatelliteChipUrl = (sceneId: string, lat: number, lon: number, radiusKm = 2) =>
  `${getApiUrl()}/api/satellite/chip?scene_id=${encodeURIComponent(sceneId)}&lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}&radius_km=${radiusKm}`;

export const getSTSSatellitePasses = (eventId: string, includeNearby = false) =>
  fetchJSON<import("./types").STSSatelliteResponse>(
    `/api/satellite/sts/${encodeURIComponent(eventId)}/passes${includeNearby ? "?include_nearby=true" : ""}`
  );

/** includeNearby must be set to render a pass from just outside the STS window. */
export const getSTSSatelliteImageUrl = (eventId: string, productId: string, includeNearby = false) =>
  `${getApiUrl()}/api/satellite/sts/${encodeURIComponent(eventId)}/image?product_id=${encodeURIComponent(productId)}${includeNearby ? "&include_nearby=true" : ""}`;

const areaQuery = (spot: { lat: number; lon: number }) => `lat=${spot.lat.toFixed(5)}&lon=${spot.lon.toFixed(5)}`;

export const getAreaPasses = (spot: { lat: number; lon: number }, signal: AbortSignal) =>
  fetchJSON<import("./types").AreaPassesResponse>(`/api/satellite/area/passes?${areaQuery(spot)}`, signal);

export const getAreaShips = (spot: { lat: number; lon: number }, acquiredAt: string, signal: AbortSignal) =>
  fetchJSON<{ ships: import("./types").AreaShip[] }>(
    `/api/satellite/area/ships?${areaQuery(spot)}&acquired_at=${encodeURIComponent(acquiredAt)}`,
    signal
  );

export const getAreaImageUrl = (spot: { lat: number; lon: number }, productId: string) =>
  `${getApiUrl()}/api/satellite/area/image?${areaQuery(spot)}&product_id=${encodeURIComponent(productId)}`;

export const getSatelliteSummary = (hours = 336) =>
  fetchJSON<import("./types").SatelliteSummary>(`/api/satellite/summary?hours=${hours}`);

// ─── Admin actions and alert rules ──────────────────────────────────────────

export class AdminKeyRejectedError extends Error {}

/** A request that only the owner may make: it changes data or starts a heavy job. */
async function adminRequest(path: string, method: string, adminKey: string, body?: object): Promise<void> {
  const res = await fetch(`${getApiUrl()}${path}`, {
    method,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${adminKey}` },
    body: body && JSON.stringify(body),
  });
  if (res.status === 401) throw new AdminKeyRejectedError();
  if (res.status === 503) throw new Error("The admin key is not set up on the server");
  if (!res.ok) throw new Error(`The server refused (error ${res.status})`);
}

export const startAdminJob = (path: string, adminKey: string) => adminRequest(path, "POST", adminKey);

const changeAlertRules = (path: string, method: string, adminKey: string, body?: object) =>
  adminRequest(`/api/alerts/rules${path}`, method, adminKey, body);

export const getAlertRules = () => fetchJSON<AlertRule[]>("/api/alerts/rules");

export const getTriggeredAlerts = (days = 7) =>
  fetchJSON<TriggeredAlert[]>(`/api/alerts/triggered?days=${days}`);

export const createAlertRule = (rule: NewAlertRule, adminKey: string) =>
  changeAlertRules("", "POST", adminKey, rule);

export const updateAlertRule = (
  ruleId: number,
  changes: Partial<Pick<AlertRule, "threshold" | "enabled">>,
  adminKey: string
) => changeAlertRules(`/${ruleId}`, "PATCH", adminKey, changes);

export const deleteAlertRule = (ruleId: number, adminKey: string) =>
  changeAlertRules(`/${ruleId}`, "DELETE", adminKey);

export const getCargoCoverage = () => fetchJSON<CargoCoverageResponse>("/api/data-quality/cargo");

export const getCrudeExportCheck = () => fetchJSON<CrudeExportCheck>("/api/data-quality/us-crude-exports");
