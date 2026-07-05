import { Skeleton, Tag } from "antd";
import type { CSSProperties } from "react";

import {
  journeyStageLabels,
  journeyStatusColors,
  journeyStatusLabels,
} from "../localization";
import type { ProjectJourney } from "../types";

interface JourneyBarProps {
  journey?: ProjectJourney;
  loading?: boolean;
}

function recommendationText(journey: ProjectJourney): string {
  const action = journey.recommended_actions[0];
  if (action?.title) return action.title;
  const novice = journey.mode_hints["novice_summary"];
  if (typeof novice === "string" && novice.trim()) return novice;
  return "";
}

const barStyle: CSSProperties = {
  display: "flex",
  alignItems: "center",
  gap: 8,
  minWidth: 0,
  overflow: "hidden",
};

const suggestionStyle: CSSProperties = {
  color: "#94a3b8",
  fontSize: 13,
  overflow: "hidden",
  textOverflow: "ellipsis",
  whiteSpace: "nowrap",
  minWidth: 0,
};

export function JourneyBar({ journey, loading }: JourneyBarProps) {
  if (loading) {
    return (
      <div style={barStyle}>
        <Skeleton.Button active size="small" style={{ width: 180 }} />
      </div>
    );
  }

  if (!journey) {
    return null;
  }

  const suggestion = recommendationText(journey);
  const showStatus = journey.status !== "idle";

  return (
    <div style={barStyle}>
      <Tag color="geekblue" style={{ marginInlineEnd: 0 }}>
        {journeyStageLabels[journey.stage]}
      </Tag>
      {showStatus ? (
        <Tag
          color={journeyStatusColors[journey.status]}
          style={{ marginInlineEnd: 0 }}
        >
          {journeyStatusLabels[journey.status]}
        </Tag>
      ) : null}
      {suggestion ? (
        <span style={suggestionStyle} title={suggestion}>
          {suggestion}
        </span>
      ) : null}
    </div>
  );
}
