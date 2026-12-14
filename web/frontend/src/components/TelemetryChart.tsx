import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { TelemetryPoint } from "../types";

export function TelemetryChart({ history, empty }: { history: TelemetryPoint[]; empty?: string | null }) {
  if (history.length === 0) {
    return <p className="py-8 text-secondary">{empty || ""}</p>;
  }
  const data = history.map((point) => ({
    ...point,
    label: point.ts.length >= 16 ? point.ts.slice(11, 16) : point.ts,
  }));
  return (
    <div className="h-[220px] w-full min-w-0">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 4, left: 4, bottom: 0 }}>
          <CartesianGrid stroke="rgba(237,237,237,0.08)" vertical={false} />
          <XAxis dataKey="label" tick={{ fill: "#85858b", fontSize: 11, fontFamily: "IBM Plex Mono" }} axisLine={false} tickLine={false} minTickGap={28} />
          <YAxis yAxisId="t" tick={{ fill: "#85858b", fontSize: 11, fontFamily: "IBM Plex Mono" }} axisLine={false} tickLine={false} width={48} domain={["auto", "auto"]} tickFormatter={(value: number) => value.toFixed(1)} />
          <YAxis yAxisId="h" orientation="right" tick={{ fill: "#85858b", fontSize: 11, fontFamily: "IBM Plex Mono" }} axisLine={false} tickLine={false} width={44} domain={["auto", "auto"]} tickFormatter={(value: number) => value.toFixed(1)} />
          <Tooltip
            contentStyle={{
              background: "#19191b",
              border: "1px solid rgba(237,237,237,0.08)",
              borderRadius: 8,
              fontFamily: "IBM Plex Mono",
              fontSize: 12,
              color: "#ededed",
            }}
          />
          <Legend wrapperStyle={{ fontSize: 12, color: "#a1a1a6" }} />
          <Line yAxisId="t" type="monotone" dataKey="temp_c" name="Temperature °C" stroke="#38bdf8" strokeWidth={1.5} dot={false} isAnimationActive={false} />
          <Line yAxisId="h" type="monotone" dataKey="humidity" name="Humidity %RH" stroke="#a1a1a6" strokeWidth={1.5} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
