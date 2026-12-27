"use client";

import { useEffect, useState } from "react";
import CargoCoverageChart from "@/components/data-quality/CargoCoverageChart";
import { getCargoCoverage } from "@/lib/api";
import type { CargoCoverageResponse } from "@/lib/types";

export default function DataQualityPage() {
  const [coverage, setCoverage] = useState<CargoCoverageResponse | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    getCargoCoverage().then(setCoverage).catch(() => setFailed(true));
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
          <p role="status">{failed ? "Data quality could not be loaded. Try again later." : "Loading…"}</p>
        )}
      </div>
    </>
  );
}
