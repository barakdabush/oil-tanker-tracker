"use client";

import { useEffect, useState } from "react";
import CargoCoverageChart from "@/components/data-quality/CargoCoverageChart";
import CrudeExportChart from "@/components/data-quality/CrudeExportChart";
import { getCargoCoverage, getCrudeExportCheck } from "@/lib/api";
import type { CargoCoverageResponse, CrudeExportCheck } from "@/lib/types";

export default function DataQualityPage() {
  const [coverage, setCoverage] = useState<CargoCoverageResponse | null>(null);
  const [coverageFailed, setCoverageFailed] = useState(false);
  const [exportCheck, setExportCheck] = useState<CrudeExportCheck | null>(null);
  const [exportCheckFailed, setExportCheckFailed] = useState(false);

  useEffect(() => {
    getCargoCoverage().then(setCoverage).catch(() => setCoverageFailed(true));
    getCrudeExportCheck().then(setExportCheck).catch(() => setExportCheckFailed(true));
  }, []);

  return (
    <>
      <div className="page-header">
        <h2>Data Quality</h2>
        <p>What we know about the ships, and what we do not</p>
      </div>
      <div className="page-body">
        {coverage ? (
          <CargoCoverageChart coverage={coverage} />
        ) : (
          <p role="status">{coverageFailed ? "Data quality could not be loaded. Try again later." : "Loading…"}</p>
        )}
        {exportCheck ? (
          <CrudeExportChart check={exportCheck} />
        ) : (
          exportCheckFailed && <p role="status">The check against US exports could not be loaded. Try again later.</p>
        )}
      </div>
    </>
  );
}
