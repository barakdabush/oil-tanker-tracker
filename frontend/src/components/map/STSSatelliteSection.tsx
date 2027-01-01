import React, { useEffect, useMemo, useState } from "react";
import type { STSEvent, STSSatellitePass, STSSatelliteResponse } from "@/lib/types";
import { getSTSSatelliteImageUrl, getSTSSatellitePasses } from "@/lib/api";
import { formatUtcDateTime, STS_COLOR_A, STS_COLOR_B } from "./utils";

function formatOffset(mins: number): string {
  const m = Math.max(0, Math.round(mins));
  if (m < 60) return `+${m}m`;
  const h = Math.floor(m / 60);
  const r = m % 60;
  return r > 0 ? `+${h}h ${r}m` : `+${h}h`;
}

function formatDur(mins: number): string {
  const m = Math.max(0, Math.round(mins));
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 48) {
    const r = m % 60;
    return r > 0 ? `${h}h ${r}m` : `${h}h`;
  }
  const d = Math.floor(h / 24);
  const rh = h % 24;
  return rh > 0 ? `${d}d ${rh}h` : `${d}d`;
}

function relationText(p: STSSatellitePass): string {
  if (p.relation === "before") return `${formatDur(p.minutes_outside_window ?? 0)} before start`;
  if (p.relation === "after") return `${formatDur(p.minutes_outside_window ?? 0)} after end`;
  return formatOffset(p.minutes_after_start);
}

function passLabel(p: STSSatellitePass): string {
  const kind = p.mission === "sentinel-1" ? "Radar" : "Optical";
  const cloud = p.cloud_cover != null ? ` · ☁ ${Math.round(p.cloud_cover)}%` : "";
  return `${kind} · ${p.satellite} · ${formatUtcDateTime(p.acquired_at)}${cloud}`;
}

/**
 * In-window passes always win. Within a group: radar first (works through cloud and at
 * night), then the clearest optical pass. Outside the window: the closest pass.
 */
function defaultPass(passes: STSSatellitePass[]): STSSatellitePass | null {
  const during = passes.filter((p) => p.in_window);
  if (during.length > 0) {
    const radar = during.find((p) => p.mission === "sentinel-1");
    if (radar) return radar;
    const optical = [...during].sort((a, b) => (a.cloud_cover ?? 100) - (b.cloud_cover ?? 100));
    return optical[0] ?? null;
  }
  const nearest = [...passes].sort(
    (a, b) => (a.minutes_outside_window ?? Infinity) - (b.minutes_outside_window ?? Infinity)
  );
  return nearest[0] ?? null;
}

function copernicusBrowserUrl(p: STSSatellitePass): string {
  const t = new Date(p.acquired_at);
  const day = t.toISOString().slice(0, 10);
  const q = new URLSearchParams({
    zoom: "14",
    lat: p.center_lat.toFixed(5),
    lng: p.center_lon.toFixed(5),
    fromTime: `${day}T00:00:00.000Z`,
    toTime: `${day}T23:59:59.999Z`,
  });
  return `https://browser.dataspace.copernicus.eu/?${q.toString()}`;
}

export const UNAVAILABLE_TEXT: Record<string, string> = {
  not_configured:
    "Image rendering needs Copernicus credentials (CDSE_CLIENT_ID / CDSE_CLIENT_SECRET) on the server.",
  upstream_unavailable: "Copernicus imagery service is temporarily unavailable. Try again in a minute.",
  quota_exceeded: "Copernicus processing quota is exhausted, so new images cannot be rendered until it resets.",
};

export function STSSatelliteSection({ event }: { event: STSEvent }) {
  const [data, setData] = useState<STSSatelliteResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [imgState, setImgState] = useState<"loading" | "ok" | "error">("loading");
  const [includeNearby, setIncludeNearby] = useState(false);

  // A different STS event starts a fresh search.
  useEffect(() => {
    setData(null);
    setError(null);
    setSelectedId(null);
    setLoading(false);
    setIncludeNearby(false);
  }, [event.id]);

  const selected = useMemo(
    () => data?.passes.find((p) => p.product_id === selectedId) ?? null,
    [data, selectedId]
  );

  useEffect(() => {
    setImgState("loading");
  }, [selectedId]);

  const search = async (nearby: boolean = includeNearby) => {
    setLoading(true);
    setError(null);
    try {
      const res = await getSTSSatellitePasses(event.id, nearby);
      setData(res);
      setSelectedId((prev) =>
        prev && res.passes.some((p) => p.product_id === prev)
          ? prev
          : defaultPass(res.passes)?.product_id ?? null
      );
    } catch {
      setError("Could not search for satellite images.");
    } finally {
      setLoading(false);
    }
  };

  const toggleNearby = (next: boolean) => {
    setIncludeNearby(next);
    if (data) void search(next);
  };

  const muted: React.CSSProperties = { color: "var(--text-muted)", fontSize: 11 };
  const inWindowCount = data ? data.passes.filter((p) => p.in_window).length : 0;

  return (
    <div data-testid="sts-satellite-section" style={{ gridColumn: "1 / -1", borderTop: "1px solid var(--border)", paddingTop: 10 }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
        <div style={{ fontWeight: 700, fontSize: 12 }}>🛰️ Satellite verification</div>
        <button
          type="button"
          data-testid="sts-satellite-search"
          onClick={() => void search()}
          disabled={loading}
          style={{
            fontSize: 11,
            padding: "4px 10px",
            borderRadius: 6,
            border: "1px solid var(--border)",
            background: "var(--bg-card)",
            color: "var(--text-primary)",
            cursor: loading ? "wait" : "pointer",
          }}
        >
          {loading ? "Searching Copernicus…" : data ? "Search again" : "Find satellite images"}
        </button>
      </div>

      <label
        style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 6, cursor: "pointer", ...muted }}
        title="Nearest Sentinel-1 / Sentinel-2 pass up to 3 days before the start and after the end. Useful context, but not taken during the transfer."
      >
        <input
          type="checkbox"
          data-testid="sts-satellite-nearby-toggle"
          checked={includeNearby}
          disabled={loading}
          onChange={(e) => toggleNearby(e.target.checked)}
        />
        Also show nearest passes just before / after the window (not proof)
      </label>

      {!data && !loading && !error && (
        <div style={{ ...muted, marginTop: 6 }}>
          Looks for Sentinel-1 radar and Sentinel-2 optical passes over this spot taken during the transfer
          window, so you can check that both tankers were really there side by side.
        </div>
      )}

      {error && (
        <div data-testid="sts-satellite-error" style={{ color: "#f87171", fontSize: 11, marginTop: 6 }}>
          {error}
        </div>
      )}

      {data && (
        <div style={{ marginTop: 6 }}>
          <div style={muted} data-testid="sts-satellite-window">
            Window: {formatUtcDateTime(data.window_start)} → {formatUtcDateTime(data.window_end)}
            {data.ongoing ? " (now, ongoing)" : ""}
          </div>

          {data.catalog_error ? (
            <div data-testid="sts-satellite-error" style={{ color: "#f87171", fontSize: 11, marginTop: 6 }}>
              {data.catalog_error}
            </div>
          ) : (
            <>
              {inWindowCount === 0 && (
                <div data-testid="sts-satellite-empty" style={{ ...muted, marginTop: 6, color: "#fbbf24" }}>
                  No Sentinel-1 or Sentinel-2 pass covered this location during the transfer window.
                  {!includeNearby && " Turn on \"nearest passes\" above to see the closest images before and after it."}
                  {includeNearby && data.passes.length === 0 &&
                    ` No pass within ${data.nearby_days ?? 3} days either side either.`}
                </div>
              )}
              <div
                role="radiogroup"
                aria-label="Satellite passes"
                style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}
              >
                {data.passes.map((p) => {
                  const active = p.product_id === selectedId;
                  const outside = !p.in_window;
                  const accent = outside ? "#f59e0b" : "#38bdf8";
                  return (
                    <button
                      key={p.product_id}
                      type="button"
                      role="radio"
                      aria-checked={active}
                      data-testid="sts-satellite-pass"
                      data-relation={p.relation}
                      title={outside ? `${p.product_id}\nOutside the STS window: context only, not proof` : p.product_id}
                      onClick={() => setSelectedId(p.product_id)}
                      style={{
                        fontSize: 11,
                        padding: "3px 8px",
                        borderRadius: 9999,
                        border: `1px ${outside ? "dashed" : "solid"} ${active || outside ? accent : "var(--border)"}`,
                        background: active ? (outside ? "rgba(245,158,11,0.15)" : "rgba(56,189,248,0.15)") : "transparent",
                        color: active ? (outside ? "#fcd34d" : "#7dd3fc") : outside ? "#fbbf24" : "var(--text-primary)",
                        cursor: "pointer",
                      }}
                    >
                      {outside ? (p.relation === "before" ? "◀ " : "▶ ") : ""}
                      {passLabel(p)}{" "}
                      <span style={{ color: "var(--text-muted)" }}>({relationText(p)})</span>
                    </button>
                  );
                })}
              </div>

              {selected && (
                <div style={{ marginTop: 8 }}>
                  {data.imagery_available ? (
                    <div
                      style={{
                        position: "relative",
                        width: "100%",
                        maxWidth: 360,
                        aspectRatio: "1 / 1",
                        background: "#0b1220",
                        borderRadius: 6,
                        overflow: "hidden",
                        border: "1px solid var(--border)",
                      }}
                    >
                      {imgState !== "error" && (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img
                          key={selected.product_id}
                          data-testid="sts-satellite-image"
                          src={getSTSSatelliteImageUrl(event.id, selected.product_id, !selected.in_window)}
                          alt={`${passLabel(selected)} over the STS location`}
                          onLoad={() => setImgState("ok")}
                          onError={() => setImgState("error")}
                          style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
                        />
                      )}
                      {imgState === "loading" && (
                        <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", ...muted }}>
                          Rendering image…
                        </div>
                      )}
                      {imgState === "error" && (
                        <div
                          data-testid="sts-satellite-image-error"
                          style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", padding: 12, textAlign: "center", ...muted }}
                        >
                          Image could not be rendered for this pass.
                        </div>
                      )}
                      {selected.vessels.map((v) => (
                        <div
                          key={v.role}
                          data-testid={`sts-satellite-marker-${v.role}`}
                          title={`AIS position of vessel ${v.role.toUpperCase()} (${v.mmsi}), nearest AIS sample ${Math.round(v.sample_gap_min)} min from the image`}
                          style={{
                            position: "absolute",
                            left: `${v.x_frac * 100}%`,
                            top: `${v.y_frac * 100}%`,
                            width: 22,
                            height: 22,
                            marginLeft: -11,
                            marginTop: -11,
                            borderRadius: "50%",
                            border: `2px solid ${v.role === "a" ? STS_COLOR_A : STS_COLOR_B}`,
                            pointerEvents: "auto",
                          }}
                        >
                          <span
                            style={{
                              position: "absolute",
                              left: v.role === "a" ? -14 : 22,
                              top: -4,
                              fontSize: 11,
                              fontWeight: 700,
                              color: v.role === "a" ? STS_COLOR_A : STS_COLOR_B,
                              textShadow: "0 0 3px #000",
                            }}
                          >
                            {v.role.toUpperCase()}
                          </span>
                        </div>
                      ))}
                      {!selected.in_window && (
                        <div
                          data-testid="sts-satellite-outside-badge"
                          style={{
                            position: "absolute",
                            left: 6,
                            top: 6,
                            fontSize: 10,
                            fontWeight: 700,
                            color: "#1c1917",
                            background: "#f59e0b",
                            padding: "2px 6px",
                            borderRadius: 4,
                          }}
                        >
                          OUTSIDE STS WINDOW · {relationText(selected)}
                        </div>
                      )}
                      <div
                        style={{
                          position: "absolute",
                          right: 6,
                          bottom: 6,
                          fontSize: 10,
                          color: "#e2e8f0",
                          background: "rgba(0,0,0,0.55)",
                          padding: "1px 6px",
                          borderRadius: 4,
                        }}
                      >
                        {(selected.radius_km * 2).toFixed(1)} km across
                      </div>
                    </div>
                  ) : (
                    <div data-testid="sts-satellite-unavailable" style={{ ...muted, color: "#fbbf24" }}>
                      {UNAVAILABLE_TEXT[data.imagery_unavailable_reason ?? ""] ?? "Satellite imagery is unavailable."}
                    </div>
                  )}

                  <div style={{ ...muted, marginTop: 6 }}>
                    {!selected.in_window && (
                      <span style={{ color: "#fbbf24" }}>
                        {selected.relation === "before"
                          ? "Taken before the transfer started: the ships may not be together yet. "
                          : "Taken after the transfer ended: the ships may already have separated. "}
                      </span>
                    )}
                    {selected.mission === "sentinel-1"
                      ? "Radar: ships are bright spots; two tankers moored together merge into one long bright return."
                      : "Optical true colour: look for two hulls touching; cloud can hide them."}
                    {selected.vessels.length > 0
                      ? " Circles show where AIS placed each vessel at the moment of the image."
                      : " No AIS position near the image time, so no vessel markers."}
                  </div>
                  <a
                    href={copernicusBrowserUrl(selected)}
                    target="_blank"
                    rel="noopener noreferrer"
                    data-testid="sts-satellite-browser-link"
                    style={{ fontSize: 11, color: "#38bdf8", display: "inline-block", marginTop: 4 }}
                  >
                    Open this day in Copernicus Browser ↗
                  </a>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
