import React from "react";
import {CalculateMetadataFunction, Composition} from "remotion";
import {CaptionsPop} from "./CaptionsPop";
import {StatCounter} from "./StatCounter";
import {TitleCard} from "./TitleCard";
import {Base} from "./common";

// Duração, tamanho e fps vêm sempre do arquivo de props validado pelo Python.
const metadata: CalculateMetadataFunction<any> = ({props}: {props: Base}) => ({
  durationInFrames: props.durationInFrames, fps: props.fps, width: props.width, height: props.height,
});

const compositions = {"captions-pop": CaptionsPop, "title-card": TitleCard, "stat-counter": StatCounter};

export const Root: React.FC = () => (
  <>
    {Object.entries(compositions).map(([id, component]) => (
      <Composition key={id} id={id} component={component as React.FC<any>} durationInFrames={120} fps={30}
        width={1080} height={1920} defaultProps={{}} calculateMetadata={metadata} />
    ))}
  </>
);
