import Link from "next/link";
import { formatDay } from "./traffic";

interface ReplayPickerProps {
  chokepointId: number;
  /** The days with counted ships, newest first. */
  days: string[];
  /** Empty: the last 24 hours. */
  day: string;
  onChangeDay: (day: string) => void;
}

/** Choose a time and watch on the map how its ships were counted. */
export default function ReplayPicker({ chokepointId, days, day, onChangeDay }: ReplayPickerProps) {
  return (
    <div className="strait-replay-picker">
      <select
        aria-label="Time to replay"
        className="replay-input"
        value={day}
        onChange={(e) => onChangeDay(e.target.value)}
      >
        <option value="">Last 24 hours</option>
        {days.map((option) => (
          <option key={option} value={option}>
            {formatDay(option)}
          </option>
        ))}
      </select>
      <Link className="replay-btn replay-btn-primary" href={`/map?strait=${chokepointId}${day && `&day=${day}`}`}>
        ▶ Replay on the map
      </Link>
    </div>
  );
}
