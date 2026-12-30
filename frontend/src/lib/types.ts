// ─── Vessel Types ───────────────────────────────────────────────────────────

/** Where a deadweight comes from; gross_tonnage and sister_ships are estimates */
export type DwtSource = "registry" | "us_fleet_list" | "hormuz_now" | "gross_tonnage" | "sister_ships";

export type TankerType = "crude" | "product" | "chemical" | "lng" | "lpg" | "special";
/** How the type is known, best first; "size" is only probable. */
export type TankerTypeSource = "registry" | "name" | "hull" | "hormuz_now" | "size";
export type SizeClass = "VLCC" | "Suezmax" | "Aframax" | "Panamax" | "MR" | "Handy" | "Small";

export type SanctionsListName = "US" | "UK";

/** Why a ship is, or may be, on a sanctions list. */
export interface SanctionMatch {
  listed_by: SanctionsListName;
  /** False: only possibly the listed ship, so never shown as sanctioned. */
  certain: boolean;
  program: string;
  listed_name: string;
  matched_on: "imo" | "mmsi";
  matched_number: number;
  /** Null when only the MMSI matches. */
  confirmed_by?: "imo" | "name" | "callsign" | null;
  /** The other MMSI that links this ship to the list. */
  same_ship_mmsi: number | null;
  /** What the list imposes, in its own words; null when it doesn't say. */
  measures?: string | null;
  /** YYYY-MM-DD; null when the list doesn't say. */
  listed_since?: string | null;
  /** The match on each other list, which can be less sure. */
  also_listed?: SanctionMatch[];
}

/** How old our copy of a sanctions list is. */
export interface SanctionsListAge {
  listed_by: SanctionsListName;
  ships: number;
  /** The date on the list itself; the US file has none. */
  list_date: string | null;
  checked_at: string;
}

export interface Vessel {
  mmsi: number;
  name: string | null;
  imo: number | null;
  ship_type: number | null;
  flag: string | null;
  callsign: string | null;
  length: number | null;
  beam: number | null;
  draft: number | null;
  dwt: number | null;
  dwt_source?: DwtSource | null;
  /** What the ship is built to carry; null = unknown */
  tanker_type?: TankerType | null;
  tanker_type_source?: TankerTypeSource | null;
  /** By deadweight, or by length when dwt is null */
  size_class?: SizeClass | null;
  /** Where the bow points, in degrees */
  last_heading?: number | null;
  /** Estimated oil on board in tonnes; 0 = empty, null = no sourced deadweight, or a gas carrier */
  cargo_tonnes?: number | null;
  cargo_tonnes_low?: number | null;
  cargo_tonnes_high?: number | null;
  cargo_fill?: number | null;
  destination: string | null;
  eta: string | null;
  last_seen: string | null;
  last_lat: number | null;
  last_lon: number | null;
  last_speed: number | null;
  last_course: number | null;
  last_source?: string | null;
  operational_state?: string | null;
  state_reason?: string | null;
  state_since?: string | null;
  current_port_id?: number | null;
  current_port_name?: string | null;
  cargo_status?: string | null;
  is_sanctioned?: boolean;
  sanctions_program?: string | null;
  /** The reason; also set when it is not certain. */
  sanction?: SanctionMatch | null;
  resolved_locode?: string | null;
  resolved_destination_name?: string | null;
  schedule_status?: string | null;
  delay_hours?: number | null;
  calculated_eta?: string | null;
  remaining_distance_nm?: number | null;
}

export type ReplayPointTuple = [number, number, number, number | null, number | null];

export interface VesselReplayTrack {
  mmsi: number;
  name: string | null;
  ship_type: number | null;
  flag: string | null;
  dwt: number | null;
  dwt_source?: DwtSource | null;
  tanker_type?: TankerType | null;
  size_class?: SizeClass | null;
  operational_state: string | null;
  is_sanctioned: boolean;
  sanction?: SanctionMatch | null;
  /** Compact tuples: [epoch_sec, lat, lon, speed_kn_or_null, course_deg_or_null] */
  points: ReplayPointTuple[];
}

export interface VesselReplayResponse {
  start_time: string;
  end_time: string;
  hours: number;
  bbox: {
    lat_min: number;
    lon_min: number;
    lat_max: number;
    lon_max: number;
  };
  vessel_count: number;
  total_points: number;
  truncated: boolean;
  spoofed_points_filtered?: number;
  vessels: VesselReplayTrack[];
}

export interface SpoofingSampleVessel {
  mmsi: number;
  name: string | null;
  flag: string | null;
  dwt: number | null;
}

export interface GNSSSpoofingEvent {
  id: string;
  region_name: string;
  center_lat: number;
  center_lon: number;
  radius_km: number;
  started_at: string;
  last_seen_at: string;
  ended_at: string | null;
  status: "active" | "ended" | string;
  severity: "moderate" | "high" | "severe" | string;
  peak_vessel_count: number;
  total_vessel_count: number;
  impacted_dwt: number;
  estimated_mbbl: number;
  sample_vessels: SpoofingSampleVessel[];
}

export interface GNSSSpoofingKPIs {
  active_zones: number;
  events_24h: number;
  events_7d: number;
  impacted_tankers_24h: number;
  impacted_tankers_7d: number;
  impacted_dwt_24h: number;
  impacted_dwt_7d: number;
  estimated_mbbl_24h: number;
  peak_severity_24h: "none" | "moderate" | "high" | "severe" | string;
  trend_7d: "escalating" | "stable" | "subsiding" | string;
  most_affected_region: string | null;
}

export interface GNSSSpoofingOverviewResponse {
  kpis: GNSSSpoofingKPIs;
  events: GNSSSpoofingEvent[];
}

export interface VesselScheduleDetail {
  mmsi: number;
  vessel_name: string | null;
  raw_destination: string | null;
  resolved_locode: string | null;
  resolved_destination_name: string | null;
  resolved_country_code: string | null;
  resolved_region: string | null;
  destination_lat: number | null;
  destination_lon: number | null;
  match_method: string | null;
  match_confidence: number | null;
  reported_eta: string | null;
  eta_updated_at?: string | null;
  original_eta: string | null;
  calculated_eta: string | null;
  remaining_distance_nm: number | null;
  assumed_speed_knots: number | null;
  delay_hours: number | null;
  eta_slippage_hours: number | null;
  schedule_status: string;
  route_type: string | null;
  route_geojson: [number, number][] | null;
  evaluated_at: string | null;
}

export interface RegionalDelayStat {
  region: string;
  total_vessels: number;
  on_time_count: number;
  slight_delay_count: number;
  delayed_count: number;
  overdue_count: number;
  on_time_pct: number;
  avg_delay_hours: number | null;
  delayed_dwt: number;
}

export interface GlobalScheduleSummary {
  total_active_vessels: number;
  evaluated_vessels: number;
  on_time_count: number;
  slight_delay_count: number;
  delayed_count: number;
  overdue_count: number;
  arrived_count: number;
  for_orders_count: number;
  stale_eta_count: number;
  unmapped_count: number;
  on_time_pct: number;
  delayed_pct: number;
  avg_delay_hours: number | null;
  delayed_dwt_total: number;
  by_region: RegionalDelayStat[];
}

export interface PortDelayStat {
  locode: string;
  port_name: string;
  country_code: string;
  region: string;
  latitude: number;
  longitude: number;
  inbound_vessels: number;
  on_time_count: number;
  delayed_count: number;
  delayed_pct: number;
  avg_delay_hours: number | null;
  total_dwt: number;
}

export interface DelayedVesselItem {
  mmsi: number;
  name: string | null;
  flag: string | null;
  dwt: number | null;
  cargo_status: string | null;
  operational_state: string | null;
  last_lat: number | null;
  last_lon: number | null;
  last_speed: number | null;
  raw_destination: string | null;
  resolved_locode: string | null;
  resolved_destination_name: string | null;
  resolved_region: string | null;
  schedule_status: string;
  reported_eta: string | null;
  original_eta: string | null;
  calculated_eta: string | null;
  remaining_distance_nm: number | null;
  delay_hours: number | null;
  eta_slippage_hours: number | null;
}

export interface DelayedVesselListResponse {
  vessels: DelayedVesselItem[];
  total: number;
}

export interface VesselListResponse {
  vessels: Vessel[];
  total: number;
  /** MMSI -> what matched the search, when not the ship's current name or MMSI. */
  also_seen_as?: Record<string, string>;
}

export interface Position {
  time: string;
  mmsi: number;
  latitude: number;
  longitude: number;
  speed: number | null;
  course: number | null;
  heading: number | null;
  draft: number | null;
}

/** Another MMSI of the same ship, whose positions are part of the trail. */
export interface JoinedMmsi {
  mmsi: number;
  name: string | null;
  /** Joined by IMO number after a silence too long to check the move. */
  probable: boolean;
}

export interface TrailResponse {
  mmsi: number;
  /** Recorded only; each carries the MMSI it was sent under. */
  positions: Position[];
  joined?: JoinedMmsi[];
}

export interface EstimatedRoutesResponse {
  /** One per requested leg; null when no sea route fits. */
  routes: ([number, number][] | null)[];
}

// ─── Port Types ─────────────────────────────────────────────────────────────

export interface Port {
  id: number;
  name: string;
  country: string | null;
  region: string | null;
  port_type: string | null;
  latitude: number;
  longitude: number;
  oil_capacity_barrels: number | null;
  max_parallel_berths?: number | null;
  live_berthed_count?: number | null; // null: unknown, we hear no ships near the port
  live_waiting_count?: number | null;
  avg_berthed_count?: number | null;
  berth_utilization_pct?: number | null;
  usage_level?: "full" | "high" | "normal" | "low" | null;
  berth_capacity_basis?: "p95_daily_berthed_90d" | "insufficient_history" | null;
  above_typical_peak?: boolean;
  berth_boundary_geojson?: any;
  anchorage_boundary_geojson?: any;
}

export interface PortListResponse {
  ports: Port[];
  total: number;
}

export interface MedianComparison {
  value: number | null;
  median: number | null;
  pct_of_median: number | null;
}

/** One UTC day. Ships: the average over the day, or the ships now for today (the last point). */
export interface PortDayPoint {
  date: string;
  inside: number | null;
  waiting: number | null;
  inbound: number | null;
  time_in_port_hours: number | null;
  wait_hours: number | null;
  time_in_port_hours_7d: number | null;
  wait_hours_7d: number | null;
}

export interface PortOverview {
  port_id: number;
  name: string;
  inside: MedianComparison;
  waiting: MedianComparison;
  inbound: MedianComparison;
  time_in_port_hours: MedianComparison & { samples: number };
  wait_hours: MedianComparison & { samples: number };
  daily: PortDayPoint[];
  vessels: Vessel[];
}

// ─── Cargo Event Types ──────────────────────────────────────────────────────

export interface CargoEvent {
  id: string;
  mmsi: number;
  port_id: number | null;
  port_name: string | null;
  event_type: "loading" | "unloading" | "unknown";
  arrival_time: string | null;
  departure_time: string | null;
  draft_arrival: number | null;
  draft_departure: number | null;
  draft_change: number | null;
  estimated_volume_barrels: number | null;
  confidence: number | null;
  created_at: string | null;
}

// ─── AIS Gap (Dark Fleet) Types ─────────────────────────────────────────────

export interface AISGap {
  id: string;
  mmsi: number;
  vessel_name?: string | null;
  gap_start: string;
  gap_end: string | null;
  last_known_lat: number | null;
  last_known_lon: number | null;
  reappear_lat: number | null;
  reappear_lon: number | null;
  distance_jumped_km: number | null;
  status: "monitoring" | "dark" | "extended_dark" | "resolved";
  spoofing_suspected: boolean;
  near_port_on_reappear: string | null;
  /** Went silent while sailing where we hear ships. A dark gap can also be a ship silent in port. */
  possibly_dark: boolean;
}

// ─── STS Event Types ────────────────────────────────────────────────────────

export interface JourneyEncounter {
  partner_mmsi: number;
  partner_name: string | null;
  partner_dwt: number | null;
  partner_sanctioned: boolean;
  partner_sanction?: SanctionMatch | null;
  start_time: string;
  end_time: string;
  verdict: "transfer" | "possible" | "supply" | "moored";
  cargo_from_mmsi: number | null;
  estimated_volume_barrels: number | null;
  draft_basis?: DraftBasis | null;
  draft_change: number | null;
  partner_draft_change: number | null;
  confidence: number;
}

export type JourneyLoad = "loaded" | "empty" | "unknown";

export interface JourneyStep {
  kind: "stop" | "sail";
  start_time: string;
  end_time: string;
  load: JourneyLoad;
  place: string | null;
  draft_in: number | null;
  draft_out: number | null;
  encounters: JourneyEncounter[];
  distance_nm: number | null;
  silent_hours: number | null;
  from_place?: string | null;
  to_place?: string | null;
}

/** Another name or MMSI of the same ship, joined by its IMO number. */
export interface OtherIdentity {
  mmsi: number;
  name: string | null;
  flag: string | null;
  first_seen: string;
  last_seen: string;
  /** Used after the identity shown. */
  newer: boolean;
  /** "gfw" when only Global Fishing Watch knows it. */
  source: "ais" | "gfw";
  /** Joined by IMO number after a silence too long to check the move. */
  probable?: boolean;
}

export interface VesselJourney {
  mmsi: number;
  name: string | null;
  destination: string | null;
  sanctioned: boolean;
  sanction?: SanctionMatch | null;
  days: number;
  steps: JourneyStep[];
  /** Newest first. Missing in answers from an older backend. */
  other_identities?: OtherIdentity[];
}

/** Where a voyage around a transfer begins or ends, and how we know. */
export interface JourneyEndpoint {
  basis: "loaded" | "departed" | "first_seen" | "local" | "unloaded" | "next_stop" | "arrived" | "declared" | "reports";
  place: string;
  /** An ETA when the basis is "declared". */
  time: string | null;
  remaining_nm: number | null;
}

export interface STSJourneyShip {
  mmsi: number;
  name: string | null;
  flag: string | null;
  dwt: number | null;
  /** Without an IMO number the sanctions check rests on the MMSI alone. */
  imo: number | null;
  /** Of the first list; null when the ship is not surely on a list. */
  sanctions_program: string | null;
  sanction?: SanctionMatch | null;
  role: "giver" | "receiver" | null;
  source: JourneyEndpoint | null;
  destination: JourneyEndpoint | null;
  /** Stops before and after the transfer, oldest first. */
  stops: { place: string; start_time: string; end_time: string }[];
  /** Newest first. Missing in answers from an older backend. */
  other_identities?: OtherIdentity[];
}

/** What a ship-to-ship meeting was for. Defined in components/sts/stsTypes.ts. */
export type STSType = "cargo" | "possible_cargo" | "gas" | "small_visit" | "fuel_supply" | "storage" | "unknown";

/** What the meeting was probably for, and why we think so. */
export interface STSFlow {
  kind: STSType;
  from_mmsi: number | null;
  confidence: "high" | "medium" | null;
  reasons: string[];
}

/** Distance between the two ships at one moment. */
export interface STSSeparation {
  time: string;
  distance_nm: number;
  /** A ship was silent around this time, so the distance is a guess. */
  estimated: boolean;
}

/** Both ships of one STS event on a shared timeline: vessel A, then vessel B. */
export interface STSJourney {
  event_id: string;
  days: number;
  meeting: {
    start_time: string;
    end_time: string;
    ongoing: boolean;
    place: string | null;
    flow: STSFlow;
    estimated_volume_barrels: number | null;
    confidence: number | null;
    /** Missing in answers from an older backend. */
    recordings?: STSMeetingTime[];
    draft_basis?: DraftBasis | null;
    draft_shared_mmsi?: number | null;
  };
  ships: STSJourneyShip[];
  /** The lists that both ships were checked against. */
  sanctions_lists?: SanctionsListAge[];
  separation: STSSeparation[];
  /** One ship stopped reporting first. Distances up to `assumed_until` take it to have stayed put. */
  silence?: { mmsi: number; since: string; assumed_until: string | null } | null;
}

export interface STSMeetingTime {
  start_time: string;
  end_time: string | null;
}

/** own: this meeting alone. split: divided between several meetings. shared: the parts are unknown. */
export type DraftBasis = "own" | "split" | "shared";

export interface STSEvent {
  id: string;
  vessel_a_mmsi: number;
  vessel_b_mmsi: number;
  vessel_a_name?: string | null;
  vessel_b_name?: string | null;
  start_time: string;
  end_time: string | null;
  lat: number | null;
  lon: number | null;
  distance_from_port_km: number | null;
  vessel_a_draft_change: number | null;
  vessel_b_draft_change: number | null;
  estimated_volume_barrels: number | null;
  status: "detected" | "ongoing" | "confirmed" | "dismissed";
  confidence: number | null;
  detection_rule?: "contact" | "alongside" | "anchorage" | null;
  cargo_transfer?: "confirmed" | "possible" | "unlikely" | "unknown" | null;
  cargo_from_mmsi?: number | null;
  sanctioned_vessel?: boolean | null;
  sts_type?: STSType | null;
  /** Who gave oil according to the type; null when unclear. */
  oil_from_mmsi?: number | null;
  /** Recorded meetings joined into this event; empty when there was only one. */
  meetings?: STSMeetingTime[];
  draft_basis?: DraftBasis | null;
  /** The ship whose draft change covers several meetings. */
  draft_shared_mmsi?: number | null;
}

// ─── Chokepoint Types ───────────────────────────────────────────────────────

export interface MonitoredZone {
  name: string;
  kind: "primary" | "corridor" | "terminal";
  min_lat: number;
  min_lon: number;
  max_lat: number;
  max_lon: number;
}

export type CoverageLevel = "high" | "medium" | "low" | "gone_quiet" | "no_data";

export interface CoverageCell {
  lat: number;
  lon: number;
  size_deg: number;
  level: CoverageLevel;
  vessels_now: number;
  sources_now: number;
  newest_age_min: number | null;
  vessels_7d: number;
}

export interface CoverageResponse {
  generated_at: string;
  window_hours: number;
  cell_deg: number;
  summary: Record<CoverageLevel, number> & { active_cells: number };
  crosscheck: {
    status: "consistent" | "both_low_consistent" | "both_low_unverified" | "no_reference";
    live_in_polygon: number;
    portwatch_7d_avg_total: number | null;
    blind_share_of_active_cells: number;
    note: string;
  };
  cells: CoverageCell[];
}

/** One grid cell of the "most common vessel paths" layer. */
export interface TrafficLaneCell {
  lat: number; // south-west corner
  lon: number;
  vessels: number; // distinct vessels whose moving track crossed this cell
}

export interface TrafficLanesResponse {
  generated_at: string;
  days: number;
  cell_deg: number;
  min_vessels: number;
  max_vessels: number;
  p90_vessels: number;
  truncated: boolean;
  /** Set when this is one fine-grid tile of a zoomed-in map rather than the world. */
  tile?: { lat: number; lon: number; size: number } | null;
  cells: TrafficLaneCell[];
}

export interface Chokepoint {
  id: number;
  name: string;
  region: string | null;
  avg_daily_oil_flow_mbd: number | null;
  congestion_threshold: number | null;
  /** Tankers that passed; null where we hear no ships. */
  current_vessel_count: number | null;
  congestion_status: "normal" | "congested" | "low" | "unknown";
  boundary_geojson?: any;
  gate_line_geojson?: any;
}

export type TrafficLevel = "far_below" | "below" | "normal" | "above" | "unknown";

export interface ChokepointTraffic {
  id: number;
  name: string;
  region: string | null;
  oil_reason: string | null;
  inward_label: string | null;
  outward_label: string | null;
  hearing: "good" | "part" | "none";
  level: TrafficLevel;
  level_source: "own" | "portwatch" | null;
  level_against: "normal" | "year_ago" | null;
  /** Ships we heard on both sides of the line; null where we hear no ships. */
  own: {
    last_24_hours: { inward: number; outward: number; loaded: number; empty: number; cargo_unknown: number };
    per_day: number | null;
    /** "At least": we cannot say that we would have heard every ship. */
    is_minimum: boolean;
    inward_per_day: number;
    outward_per_day: number;
    normal_per_day: number | null;
    level: TrafficLevel;
  } | null;
  /** The satellite count of IMF PortWatch, some days late. */
  portwatch: {
    last_day: string;
    per_day: number | null;
    normal_per_day: number | null;
    year_ago_per_day: number | null;
    level: TrafficLevel;
  } | null;
}

export interface ChokepointHistory {
  id: number;
  name: string;
  inward_label: string | null;
  outward_label: string | null;
  /** null: no data that day, not zero ships. */
  days: { day: string; inward: number | null; outward: number | null; portwatch: number | null }[];
}

export interface ChokepointReplay {
  id: number;
  name: string;
  inward_label: string | null;
  outward_label: string | null;
  /** (lat, lon) */
  line: [number, number][];
  inward_side: [number, number];
  outward_side: [number, number];
  start_time: string;
  end_time: string;
  /** Too few ships were heard near the line to trust that these are all. */
  few_heard: boolean;
  passages: { mmsi: number; passed_at: string; inward: boolean; silence_hours: number }[];
  vessels: VesselReplayTrack[];
}

// ─── Analytics Types ────────────────────────────────────────────────────────

export interface FlowDataPoint {
  source_region: string;
  destination_region: string;
  volume_barrels: number;
  vessel_count: number;
}

export interface VolumeOverTime {
  date: string;
  volume_barrels: number;
  event_count: number;
}

export interface TopRoute {
  origin_port: string;
  destination_port: string;
  voyage_count: number;
  total_volume_barrels: number;
}

export interface FleetStatus {
  total_vessels: number;
  in_transit: number;
  /** At a berth. */
  at_port: number;
  /** At anchor near a port. */
  waiting: number;
  stopped_at_sea: number;
  state_unknown: number;
  /** Possibly AIS off: went silent while sailing where we hear ships. */
  currently_dark: number;
  /** Silent in port, at anchor or for a reason that we do not know. */
  silent_unclear: number;
  out_of_range: number;
  silent_not_judged: number;
  loaded: number;
  ballast: number;
}

export interface DashboardStats {
  fleet: FleetStatus;
  active_alerts: number;
  ongoing_sts_events: number;
  /** Clearly more ships than normal. */
  congested_chokepoints: number;
  /** Clearly more or fewer ships than normal. */
  unusual_chokepoints: number;
  /** Open alerts of the user's rules, without those about an unusual chokepoint. */
  rule_alerts: number;
  recent_cargo_events: CargoEvent[];
  daily_volume_barrels: number;
}

// ─── Ingestion Analytics Types ──────────────────────────────────────────────

export interface IngestionDataPoint {
  timestamp: string;
  vessel_positions: number;
  chokepoint_transits: number;
  sts_events: number;
  ais_gaps: number;
  cargo_events: number;
}

export interface PositionSourceStat {
  source: string;
  count: number;
  percentage: number;
}

// ─── Global Oil Market / ML Feature Types ───────────────────────────────────

export interface MarketSnapshotResponse {
  snapshot_date: string;
  is_first_day_without_barges?: boolean;
  total_active_vessels: number;
  vessels_in_transit: number;
  vessels_at_port: number;
  avg_fleet_speed: number | null; // Knots, of the tankers that sail
  is_coverage_step?: boolean; // We heard far more or fewer ships than the day before
  vessels_idle_gt_48h: number;
  dark_vessels_count: number;
  new_ais_gaps_24h: number;
  resolved_gaps_24h: number;
  avg_gap_duration_hours: number;
  sts_events_24h: number;
  sts_confirmed_24h: number;
  chokepoint_transits_24h: number;
  strait_of_hormuz_transits: number;
  cape_of_good_hope_transits?: number | null;
  bab_el_mandeb_transits?: number | null;
  suez_canal_transits?: number | null;
  strait_of_malacca_transits?: number | null;
  panama_canal_transits?: number | null;
  turkish_straits_transits?: number | null;
  danish_straits_transits?: number | null;
  other_straits_transits?: number | null;
  other_straits_traffic_share_pct?: number | null;
  avg_chokepoint_transit_min?: number | null;
  cape_of_good_hope_avg_transit_min?: number | null;
  other_straits_avg_transit_min?: number | null;
  hormuz_bab_avg_transit_min?: number | null;
  portwatch_cape_tankers?: number | null;
  portwatch_other_straits_tankers?: number | null;
  portwatch_hormuz_tankers?: number | null;
  portwatch_hormuz_capacity_tanker?: number | null;
  portwatch_bab_el_mandeb_tankers?: number | null;
  portwatch_suez_tankers?: number | null;
  hormuz_crisis_pressure?: number | null;
  hormuz_escalation_prob?: number | null;
  hormuz_stranded_vessels?: number | null;
  hormuz_incidents_count?: number | null;
  gdelt_strait_risk_vol?: number | null;
  gdelt_strait_tone?: number | null;
  cargo_events_24h: number;
  estimated_volume_barrels_24h: number;
  anchored_waiting_count?: number | null;
  avg_port_wait_hours?: number | null;
  port_congestion_pct?: number | null;
  floating_storage_count?: number | null;
  in_transit_laden_count?: number | null;
  in_transit_ballast_count?: number | null;
  news_event_count_24h?: number | null;
  news_max_rank_24h?: number | null;
  news_net_impact_1d?: number | null;
  news_net_impact_7d?: number | null;
  news_supply_risk_score?: number | null;
  news_sanctions_pressure_7d?: number | null;
  news_opec_signal_7d?: number | null;
  news_hormuz_x_transit_drop?: number | null;
  news_sanctions_x_dark_fleet?: number | null;
  brent_close_usd: number | null;
  wti_close_usd: number | null;
}

export type PortStatusLevel = "congested" | "elevated" | "normal" | "low_data";

export interface PortCongestionItem {
  port_id: number;
  name: string;
  country: string | null;
  region: string | null;
  port_type: string | null;
  latitude?: number | null;
  longitude?: number | null;
  berthed_count: number;
  max_parallel_berths?: number | null;
  berth_utilization_pct?: number | null;
  usage_level?: "full" | "high" | "normal" | "low" | null;
  berth_capacity_basis?: "p95_daily_berthed_90d" | "insufficient_history" | null;
  above_typical_peak?: boolean;
  anchored_waiting_count: number;
  active_waiting_count?: number;
  long_stay_count?: number;
  total_count?: number;
  laden_waiting_count?: number;
  ballast_waiting_count?: number;
  unknown_cargo_waiting_count?: number;
  wait_known_count?: number;
  avg_wait_hours: number | null;
  median_wait_hours?: number | null;
  active_median_wait_hours?: number | null;
  p90_wait_hours?: number | null;
  max_wait_hours?: number | null;
  total_dwt_waiting?: number | null;
  total_dwt_berthed?: number | null;
  dwt_known_waiting_count?: number;
  dwt_known_berthed_count?: number;
  history_days?: number;
  baseline_days?: number;
  prev_7d_median_waiting?: number | null;
  prev_7d_median_berthed?: number | null;
  /** Finished waits (arrival to first berth, once per call) of calls berthed in the last 7 days. */
  finished_berthings_7d?: number;
  finished_waited_7d?: number;
  finished_avg_wait_hours_7d?: number | null;
  finished_median_wait_hours_7d?: number | null;
  finished_p90_wait_hours_7d?: number | null;
  queue_delta_vs_7d?: number | null;
  queue_delta_pct_vs_7d?: number | null;
  status?: PortStatusLevel;
  status_reason?: string;
  data_notes?: string[];
  utilization_pct: number | null;
}

export interface PortRegionSummary {
  region: string;
  status: PortStatusLevel;
  ports_count: number;
  anchored_waiting_count: number;
  active_waiting_count: number;
  long_stay_count: number;
  berthed_count: number;
  median_wait_hours: number | null;
  queue_delta_vs_7d: number | null;
  queue_delta_pct_vs_7d: number | null;
  congested_ports: string[];
}

export interface PortAnomalyItem {
  type: "bottleneck" | "surge" | "long_stay_outliers" | "data_gap";
  severity: "high" | "medium" | "info";
  port_id: number | null;
  port_name: string | null;
  title: string;
  detail: string;
}

export interface GlobalPortTrendPoint {
  date: string;
  /** Average over the day at the ports that we could follow; null when too many of them were unknown. */
  berthed_count: number | null;
  anchored_waiting_count: number | null;
  active_ports_count: number;
  median_wait_hours: number | null;
}

export interface PortsSummaryResponse {
  global_status: PortStatusLevel;
  headline: string;
  conclusions: string[];
  kpis: {
    active_ports_count: number;
    congested_count: number;
    elevated_count: number;
    normal_count: number;
    low_data_count: number;
    total_waiting: number;
    total_active_waiting: number;
    total_long_stay: number;
    total_berthed: number;
    global_median_wait_hours: number | null;
    waiting_delta_7d: number | null;
    waiting_delta_pct_7d: number | null;
    berthed_delta_7d: number | null;
    berthed_delta_pct_7d: number | null;
    comparable_ports_count: number;
    dwt_known_waiting_count: number;
  };
  regions: PortRegionSummary[];
  anomalies: PortAnomalyItem[];
  global_trend: GlobalPortTrendPoint[];
  ports: PortCongestionItem[];
}

/** Ships: the average over the UTC day, null when unknown. The last day holds the ships now. */
export interface PortHistoryPoint {
  date: string;
  berthed_count: number | null;
  anchored_waiting_count: number | null;
  avg_wait_hours: number | null;
  median_wait_hours?: number | null;
  utilization_pct: number | null;
  /** Calls that berthed this UTC day, and their finished waits (arrival to first berth). */
  berthings?: number;
  waited_berthings?: number;
  unknown_arrival_berthings?: number;
  finished_avg_wait_hours?: number | null;
  finished_median_wait_hours?: number | null;
  finished_p90_wait_hours?: number | null;
}

export interface PortHistoryResponse {
  port_id: number;
  name: string;
  country: string | null;
  region: string | null;
  days: number;
  series: PortHistoryPoint[];
}

export interface PortTrendPoint {
  date: string;
  port_id: number;
  berthed_count: number;
  anchored_waiting_count: number;
  total_count: number;
  avg_wait_hours: number | null;
  median_wait_hours: number | null;
  utilization_pct: number | null;
  data_source?: "live" | "backfill";
}

export type CoverageStatus = "ok" | "partial" | "blind";

export interface DataCoverageDay {
  date: string;
  status: CoverageStatus;
  reason: string | null;
  positions: number;
  vessels: number;
  active_hours: number;
  baseline_vessels: number | null;
  vessel_ratio: number | null;
  port_stats_ports: number;
  port_stats_source: "live" | "backfill" | "none" | null;
}

export interface PortTrendsResponse {
  days: number;
  coverage?: DataCoverageDay[];
  ports: { port_id: number; name: string; country: string | null; region: string | null }[];
  series: PortTrendPoint[];
}

export type VoyageState = "at_port" | "anchorage" | "approaching" | "in_transit";

export interface VoyageProfilePoint {
  time: string;
  speed_knots: number | null;
  draft_m: number | null;
  distance_to_dest_nm: number | null;
  state: VoyageState;
  port_name: string | null;
}

export interface VoyageProfileResponse {
  mmsi: number;
  name: string | null;
  hours: number;
  destination: { raw: string | null; name: string | null; lat: number | null; lon: number | null };
  points: VoyageProfilePoint[];
}

export interface PortVesselItem {
  mmsi: number;
  name: string | null;
  flag: string | null;
  dwt: number | null;
  draft: number | null;
  cargo_status: string | null;
  operational_state: string | null;
  state_reason?: string | null;
  state_since: string | null;
  wait_hours: number | null;
  last_speed: number | null;
  last_seen: string | null;
  destination: string | null;
}

export interface PortVesselsResponse {
  port_id: number;
  name: string;
  total: number;
  returned?: number;
  vessels: PortVesselItem[];
}

// ─── News & Event Intelligence Types ────────────────────────────────────────

export interface NewsArticleItem {
  id: number;
  source: string;
  source_tier: number;
  title: string;
  url: string;
  published_at: string;
  gdelt_tone: number | null;
}

export interface EventPriceReaction {
  symbol: string;
  price_t0: number | null;
  ret_pre_24h: number | null;
  ret_pre_4h: number | null;
  ret_1h: number | null;
  ret_4h: number | null;
  ret_24h: number | null;
  ret_3d: number | null;
  ret_7d: number | null;
  ret_14d: number | null;
  z_1h: number | null;
  z_4h: number | null;
  z_24h: number | null;
  z_3d: number | null;
  z_7d: number | null;
  z_14d: number | null;
  max_computed_horizon: string | null;
}

export interface SimilarNewsAnalog {
  event_id: number;
  headline: string;
  event_type: string;
  event_type_label: string;
  first_seen_at: string;
  similarity: number;
  ret_4h_pct: number | null;
  ret_24h_pct: number | null;
  ret_3d_pct: number | null;
  ret_7d_pct: number | null;
}

/** Real price moves after similar past events. The figures are null when there are too few events. */
export interface SimilarEventHistory {
  event_count: number;
  event_day_count: number;
  min_event_days: number;
  median_pct: number | null;
  lowest_pct: number | null;
  highest_pct: number | null;
}

export interface HorizonPrediction {
  horizon: string;
  expected_return_pct: number;
  range_low_pct: number;
  range_high_pct: number;
  confidence_pct: number;
  directional_agreement_pct: number | null;
  analog_count: number;
  target_at?: string | null;
  is_matured?: boolean;
  predicted_price_usd?: number | null;
  actual_return_pct?: number | null;
  actual_price_usd?: number | null;
  error_pct?: number | null;
  abs_error_pct?: number | null;
  direction_correct?: boolean | null;
  history?: SimilarEventHistory | null;
}

export interface EventPricePrediction {
  symbol: string;
  peak_horizon: string;
  direction: "bullish" | "bearish" | "neutral";
  expected_return_pct: number;
  range_low_pct: number;
  range_high_pct: number;
  confidence_pct: number;
  analog_count: number;
  avg_similarity: number;
  similarity_mode: string;
  narrative: string;
  anchored_at?: string | null;
  price_t0?: number | null;
  active_horizon?: string | null;
  is_live?: boolean;
  horizons: Record<string, HorizonPrediction>;
  analogs: SimilarNewsAnalog[];
}

export interface ReplayPricePoint {
  date: string;
  price_usd: number;
}

export interface ReplayFeatureHorizonPoint {
  horizon: string;
  days: number;
  target_date: string;
  predicted_return_pct: number;
  predicted_price_usd: number;
  band_low_usd?: number | null;
  band_high_usd?: number | null;
  actual_price_usd: number | null;
  actual_return_pct: number | null;
  abs_error_pct: number | null;
  abs_error_usd: number | null;
  direction_correct: boolean | null;
}

export interface ReplayFeatureSeries {
  key: string;
  label: string;
  score: number;
  weight: number;
  has_data?: boolean;
  data_note?: string | null;
  points: ReplayFeatureHorizonPoint[];
  matured_horizons: number;
  direction_hits: number;
  avg_abs_error_pct: number | null;
  avg_abs_error_usd: number | null;
  is_winner: boolean;
}

export interface ForecastReplayResponse {
  symbol: string;
  symbol_label: string;
  anchor_date: string;
  anchor_price_usd: number;
  latest_actual_date: string;
  is_live: boolean;
  daily_vol_pct: number;
  actual_prices: ReplayPricePoint[];
  selectable_dates: string[];
  features: ReplayFeatureSeries[];
  winner_key: string | null;
  winner_label: string | null;
}

export interface NewsEventResponse {
  id: number;
  headline: string;
  summary: string | null;
  event_type: string;
  event_type_label: string;
  chokepoints: string[];
  entities: string[];
  primary_region: string;
  first_seen_at: string;
  market_aligned_at: string;
  article_count: number;
  distinct_sources: number;
  max_source_tier: number;
  novelty_score: number;
  effective_direction: number;
  effective_severity: number;
  prior_rank_score: number;
  learned_impact_score: number | null;
  llm_enriched: boolean;
  llm_confidence: number | null;
  llm_estimated_mbpd: number | null;
  llm_rationale: string | null;
  brent_impact: EventPriceReaction | null;
  wti_impact: EventPriceReaction | null;
  prediction?: EventPricePrediction | null;
  articles: NewsArticleItem[];
}

// ─── Unified Bottom-Line Oil Price Forecast Types ───────────────────────────

export interface ForecastPillar {
  key: string;
  label: string;
  score: number;
  weight: number;
  direction: "bullish" | "bearish" | "neutral";
  summary: string;
  metrics: string[];
}

export interface ForecastDriver {
  source_type: "news" | "chokepoint" | "dark_fleet" | "market" | string;
  title: string;
  impact_direction: "bullish" | "bearish" | "neutral";
  expected_move_pct: number | null;
  horizon: string | null;
  confidence_pct: number | null;
  detail: string;
}

export interface VolatilityAlertSignal {
  threshold_pct: number | null;
  live_prob_pct: number | null;
  alert_state: "High Volatility Alert" | "Moderate" | "Calm Regime" | string;
  indep_accuracy_pct: number | null;
  indep_samples: number;
  hc_accuracy_pct: number | null;
  hc_samples: number;
  tier1_accuracy_pct: number | null;
  tier1_samples: number;
  tier1_p_value: number | null;
  roc_auc: number | null;
  trained_at?: string | null;
  explanation: string;
}

export interface SupplyShockSpikeSignal {
  threshold_pct: number | null;
  live_spike_prob_pct: number | null;
  alert_state: "Spike Risk Elevated" | "Normal" | string;
  base_rate_pct: number | null;
  alert_precision_pct: number | null;
  alert_samples: number;
  lift_x: number | null;
  indep_p_value: number | null;
  roc_auc: number | null;
  trained_at?: string | null;
  explanation: string;
}

export interface HorizonForecast {
  horizon: string;
  verdict: string;
  direction: "bullish" | "bearish" | "neutral";
  predicted_return_pct: number;
  predicted_price_usd: number | null;
  price_low_usd: number | null;
  price_high_usd: number | null;
  confidence_pct: number;
  pillar_return_pct: number;
  ml_return_pct: number | null;
  ml_weight: number;
  backtest_hit_rate_pct: number | null;
  backtest_mae_pct: number | null;
  backtest_samples: number;
  high_conviction_hit_rate_pct?: number | null;
  high_conviction_samples?: number;
  indep_hit_rate_pct?: number | null;
  indep_samples?: number;
  indep_p_value?: number | null;
  up_wave_prob_pct?: number | null;
  down_wave_prob_pct?: number | null;
  range_prob_pct?: number | null;
  wave_state?: string;
  model_name?: string;
  volatility_alert?: VolatilityAlertSignal | null;
  spike_radar?: SupplyShockSpikeSignal | null;
}

export interface DeepHorizonForecast {
  horizon: string;
  days: number;
  direction: "bullish" | "bearish" | "neutral";
  conviction: "High" | "Medium" | "Low";
  predicted_return_pct: number;
  predicted_price_usd: number;
  band70_low_usd: number;
  band70_high_usd: number;
  band90_low_usd: number;
  band90_high_usd: number;
  band70_low_pct: number;
  band70_high_pct: number;
  expected_vol_pct: number;
  prob_up_pct: number;
  prob_range_pct: number;
  prob_down_pct: number;
}

export interface DeepModelForecast {
  model_name: string;
  symbol: string;
  as_of_date: string;
  current_price_usd: number;
  daily_vol_pct: number;
  n_models: number;
  data_cutoff?: string | null;
  horizons: Record<string, DeepHorizonForecast>;
  backtest_summary?: Record<string, number>;
}

export interface ModelGate {
  status: "passed" | "failed" | "unvalidated";
  show: boolean;
  reasons: string[];
  metrics: Record<string, number | null>;
  limits: Record<string, unknown>;
  validated_at: string | null;
}

export interface BottomLineForecastResponse {
  symbol: string;
  symbol_label: string;
  as_of: string;
  current_price_usd: number | null;
  price_date: string | null;
  daily_vol_pct: number;
  composite_score: number | null; // null while the forecast is withheld
  primary_horizon: string;
  verdict: string;
  direction: "bullish" | "bearish" | "neutral";
  headline_summary: string;
  horizons: Record<string, HorizonForecast>;
  pillars: ForecastPillar[];
  top_drivers: ForecastDriver[];
  active_news_count_48h: number;
  analog_memory_size: number;
  latest_briefing_bias: string | null;
  latest_briefing_summary: string | null;
  deep_model?: DeepModelForecast | null;
  forecast_withheld?: boolean;
  withheld_reason?: string | null;
  model_gates?: Record<string, ModelGate>;
}

export interface FeatureImportanceItem {
  feature: string;
  label: string;
  group: string;
  importance_pct: number;
  std_pct: number;
  in_active_model: boolean;
  status: "helpful" | "neutral" | "noisy";
}

export interface FeatureImportanceResponse {
  symbol: string;
  symbol_label: string;
  horizon: string;
  include_all_candidates: boolean;
  train_days: number;
  test_days: number;
  baseline_oos_accuracy_pct: number | null;
  features: FeatureImportanceItem[];
}

export interface HorizonStatCell {
  horizon: string;
  sample_count: number;
  mean_ret_pct: number | null;
  median_ret_pct: number | null;
  mean_z: number | null;
  hit_rate_pct: number | null;
  t_stat: number | null;
  shrunk_weight: number;
}

export interface ImpactMatrixRow {
  event_type: string;
  event_type_label: string;
  total_events: number;
  peak_horizon: string | null;
  peak_mean_ret_pct: number | null;
  peak_hit_rate_pct: number | null;
  peak_t_stat: number | null;
  persistence_label: string;
  half_life_hours: number | null;
  horizons: Record<string, HorizonStatCell>;
}

export interface ImpactMatrixResponse {
  symbol: string;
  as_of_date: string | null;
  horizon_order: string[];
  rows: ImpactMatrixRow[];
}

export interface NewsSummaryResponse {
  events_24h: number;
  high_impact_events_24h: number;
  total_events_30d: number;
  net_pressure_24h: number;
  net_pressure_score?: number;
  pressure_label: string;
  top_event_24h: NewsEventResponse | null;
  strongest_learned_driver: ImpactMatrixRow | null;
  llm_enabled: boolean;
  llm_provider: string | null;
  scoring_mode: string;
}

export interface AIMarketBriefingResponse {
  id: number;
  window_days: number;
  model_used: string | null;
  market_bias: "bullish" | "bearish" | "neutral" | "mixed";
  confidence: number | null;
  executive_summary: string;
  key_points: string[];
  watch_items: string[];
  full_markdown: string | null;
  created_at: string;
}

// ─── Satellite SAR Detection Types ──────────────────────────────────────────

export interface SatelliteDetection {
  id: string;
  source: string; // "copernicus_s1" | "gfw_sar"
  scene_id: string | null;
  detected_at: string;
  latitude: number;
  longitude: number;
  chokepoint_name: string | null;
  estimated_length_m: number | null;
  radar_strength_db: number | null;
  confidence: number | null;
  is_dark: boolean;
  matched_mmsi: number | null;
  matched_vessel_name: string | null;
  match_distance_km: number | null;
  detection_count: number;
}

export interface SatelliteDetectionListResponse {
  detections: SatelliteDetection[];
  total: number;
  dark_total: number;
  matched_total: number;
}

export interface SatelliteScene {
  scene_id: string;
  satellite: string;
  chokepoint_name: string;
  acquired_at: string;
  status: string;
  detections_count: number;
  dark_detections_count: number;
  processed_at: string | null;
}

export interface SatelliteSummary {
  total_detections: number;
  dark_detections: number;
  matched_detections: number;
  by_source: Record<string, number>;
  latest_scene: SatelliteScene | null;
  sources_configured: Record<string, boolean>;
  imagery_available?: boolean;
  imagery_unavailable_reason?: string | null;
}

// ─── Port barrel volumes (loaded / discharged per day) ─────────────────────

export interface PortVolumeDay {
  date: string;
  loaded_bbl: number;
  discharged_bbl: number;
  net_bbl: number;
  loading_events: number;
  discharge_events: number;
  calls_seen: number;
  coverage: CoverageStatus | "unknown";
  // IMF PortWatch benchmark (tanker export / import converted to barrels); null where it has no row yet.
  ext_loaded_bbl?: number | null;
  ext_discharged_bbl?: number | null;
  ext_tanker_calls?: number | null;
}

export interface PortVolumesComparison {
  days: number;
  from: string;
  to: string;
  ours_loaded_bbl: number;
  ext_loaded_bbl: number;
  loaded_ratio: number | null;
  ours_discharged_bbl: number;
  ext_discharged_bbl: number;
  discharged_ratio: number | null;
  ours_calls_seen: number;
  ext_tanker_calls: number;
}

export interface PortVolumesExternal {
  source: string;
  portid: string;
  portname: string | null;
  latest_date: string | null;
  barrels_per_tonne: number;
  comparison: PortVolumesComparison | null;
}

export interface PortVolumesResponse {
  port_id: number;
  port_name: string;
  country: string | null;
  days: number;
  method: "draft_change";
  // First day in the window a tanker was recorded at this port; earlier days are blind. null: never in the window.
  tracked_since?: string | null;
  summary: {
    loaded_bbl: number;
    discharged_bbl: number;
    loading_events: number;
    discharge_events: number;
    calls_seen: number;
    role: "export" | "import" | "mixed" | "idle";
    blind_days: number;
  };
  external: PortVolumesExternal | null;
  series: PortVolumeDay[];
}

// ─── STS satellite verification ─────────────────────────────────────────────

export interface STSSatelliteVessel {
  mmsi: number;
  role: "a" | "b";
  lat: number;
  lon: number;
  x_frac: number;
  y_frac: number;
  sample_gap_min: number;
  interpolated: boolean;
}

export interface STSSatellitePass {
  product_id: string;
  mission: "sentinel-1" | "sentinel-2";
  satellite: string;
  acquired_at: string;
  cloud_cover: number | null;
  /** "during" = taken inside the STS window; "before"/"after" = nearest pass outside it (context only). */
  relation: "during" | "before" | "after";
  in_window: boolean;
  minutes_after_start: number;
  minutes_outside_window: number | null;
  center_lat: number;
  center_lon: number;
  radius_km: number;
  vessels: STSSatelliteVessel[];
}

export interface STSSatelliteResponse {
  event_id: string;
  window_start: string;
  window_end: string;
  ongoing: boolean;
  passes: STSSatellitePass[];
  nearby_days: number | null;
  imagery_available: boolean;
  imagery_unavailable_reason: string | null;
  catalog_error: string | null;
}

// ─── Global oil on water (own-AIS estimate) ────────────────────────────────

export interface OilOnWaterBucket {
  ships: number;
  bbl: number;
}

export interface OilOnWaterCurrent {
  total_bbl: number;
  low_bbl: number;
  high_bbl: number;
  ships_counted: number;
  ships_live: number;
  ships_carried: number;
  ships_expired: number;
  ships_laden: number;
  ships_ballast: number;
  ships_unknown: number;
  random_sigma_bbl: number;
  systematic_bbl: number;
  /** By what the ship does; out_of_range and dark ships are silent. Absent in older estimates. */
  by_state?: Record<string, OilOnWaterBucket>;
  by_basis: Record<string, OilOnWaterBucket>;
  laden_share_by_class: Record<string, number>;
  untracked_extrapolated_bbl: number;
}

export interface OilOnWaterPoint {
  time: string;
  total_bbl: number;
  low_bbl: number;
  high_bbl: number;
  ships_live: number;
  ships_carried: number;
}

export interface OilOnWaterResponse {
  as_of: string;
  method: string;
  current: OilOnWaterCurrent;
  /** The first estimate that counts a ship with several MMSIs once; null when the history has no such step. */
  counted_once_since?: { time: string; ships: number; bbl: number } | null;
  /** The first estimate with the present cargo calculation; null when the history has no such step. */
  calculation_changed_at?: string | null;
  history: OilOnWaterPoint[];
}

export interface OilFlowDay {
  date: string;
  loads_bbl: number;
  loads: number;
  discharges_bbl: number;
  discharges: number;
  ships_observed: number;
}

export interface OilFlowBand {
  well_observed_ships: number;
  turnover_per_day: number | null;
  turnover_low: number | null;
  turnover_high: number | null;
  turnover_source: "own" | "pooled";
  stock_share: number | null;
}

export interface OilFlowCurrent {
  window_start: string;
  window_end: string;
  window_days: number;
  drafts_reliable_since: string;
  stock_as_of: string | null;
  weighting: "by_band" | "pooled" | "none";
  bands: Partial<Record<"crude" | "product", OilFlowBand>>;
  reversals_dropped: number;
  flow_bbl_d: number | null;
  flow_low_bbl_d: number | null;
  flow_high_bbl_d: number | null;
  stock_bbl: number | null;
  stock_low_bbl: number | null;
  stock_high_bbl: number | null;
  turnover_per_day: number | null;
  days_aboard: number | null;
  pooled_turnover_per_day: number | null;
  pooled_turnover_low: number | null;
  pooled_turnover_high: number | null;
  discharge_turnover_per_day: number | null;
  well_observed_ships: number;
  observed_loads_bbl_d: number;
  observed_discharges_bbl_d: number;
  observed_loads: number;
  observed_discharges: number;
  days: OilFlowDay[];
}

export interface OilFlowPoint {
  time: string;
  flow_bbl_d: number | null;
  flow_low_bbl_d: number | null;
  flow_high_bbl_d: number | null;
  turnover_per_day: number | null;
  well_observed_ships: number;
  observed_loads_bbl_d: number | null;
}

export interface OilFlowResponse {
  as_of: string | null;
  method: string;
  /** When the present cargo calculation was first used; null when it is older than the days asked for. */
  calculation_changed_at?: string | null;
  current: OilFlowCurrent | null;
  history: OilFlowPoint[];
}

// ─── Alert rules ────────────────────────────────────────────────────────────

export type AlertMetric = "port_wait_hours" | "port_waiting_ships" | "chokepoint_transits" | "brent_price";
export type AlertDirection = "up" | "down" | "any";
export type AlertUnit = "absolute" | "percent";

export interface NewAlertRule {
  metric: AlertMetric;
  target_id: number | null; // null watches every port or strait
  direction: AlertDirection;
  threshold: number;
  unit: AlertUnit;
}

export interface AlertRule extends NewAlertRule {
  id: number;
  target_name: string | null;
  enabled: boolean;
}

export interface TriggeredAlert {
  id: number;
  rule_id: number;
  metric: AlertMetric;
  target_id: number;
  target_name: string;
  current_value: number;
  baseline_value: number;
  started_at: string;
  resolved_at: string | null;
}

/** Ships of one size, by what we know of their cargo capacity and of the cargo on board */
export interface CargoCoverage {
  size_class: string | null;
  ships: number;
  capacity_sourced: number;
  capacity_estimated: number;
  capacity_unknown: number;
  cargo_estimated: number;
  cargo_gas: number;
  cargo_unknown: number;
}

export interface CargoCoverageResponse {
  checked_at: string;
  window_days: number;
  total: CargoCoverage;
  sizes: CargoCoverage[];
}

/** One week, Saturday to Friday, in thousand barrels a day. `ours_*` is null when we were not listening all week */
export interface CrudeExportWeek {
  week_ending: string;
  official_kbd: number;
  ours_kbd: number | null;
  ours_possible_kbd: number | null;
  loadings: number;
  unmeasured_calls: number;
}

export interface CrudeExportCheck {
  weeks: CrudeExportWeek[];
  compared_weeks: number;
  share_pct: number | null;
  share_possible_pct: number | null;
  ports: { name: string; ours_kbd: number }[];
}
