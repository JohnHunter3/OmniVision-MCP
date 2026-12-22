import React from "react";
import {AbsoluteFill, interpolate, random, useCurrentFrame, useVideoConfig} from "remotion";

export type Base = {
  durationInFrames: number; fps: number; width: number; height: number;
  transparent: boolean; accent: string; background: string;
};

export const FONT = "Montserrat, Poppins, Inter, Roboto, 'Open Sans', 'Noto Sans', sans-serif";

export const clamp = {extrapolateLeft: "clamp", extrapolateRight: "clamp"} as const;

/** Unidade relativa: 1u = 1px num quadro de 1080 no lado menor. */
export const useUnit = () => {
  const {width, height} = useVideoConfig();
  return Math.min(width, height) / 1080;
};

/** Maior tamanho (até `size`) em que o texto cabe em `maxWidth`. */
export const fit = (text: string, maxWidth: number, size: number, weight = 900) => {
  const ctx = document.createElement("canvas").getContext("2d")!;
  ctx.font = `${weight} ${size}px ${FONT}`;
  const measured = ctx.measureText(text).width;
  return measured > maxWidth ? (size * maxWidth) / measured : size;
};

/** Fundo com gradiente, brilhos à deriva e grade sutil. */
export const Backdrop: React.FC<{color: string; accent: string}> = ({color, accent}) => {
  const frame = useCurrentFrame();
  const {width, height, fps} = useVideoConfig();
  const size = Math.max(width, height);
  const t = frame / fps;
  return (
    <AbsoluteFill style={{backgroundColor: color, overflow: "hidden"}}>
      {[0, 1, 2].map((i) => {
        const d = size * (0.7 + random(`d${i}`) * 0.3);
        const x = width * [0.05, 0.95, 0.4][i] + Math.sin(t * 0.6 + i * 2) * size * 0.05;
        const y = height * [0.12, 0.8, 1.02][i] + Math.cos(t * 0.5 + i) * size * 0.04;
        const tone = i === 1 ? "#4F6BFF" : accent;
        return (
          <div key={i} style={{position: "absolute", left: x - d / 2, top: y - d / 2, width: d, height: d,
            background: `radial-gradient(closest-side, ${tone}44, ${tone}00)`}} />
        );
      })}
      <AbsoluteFill style={{
        backgroundImage: "linear-gradient(#ffffff0a 1px, transparent 1px), linear-gradient(90deg, #ffffff0a 1px, transparent 1px)",
        backgroundSize: `${size / 24}px ${size / 24}px`,
        backgroundPosition: `${t * 6}px ${t * 10}px`,
      }} />
      <AbsoluteFill style={{background: "radial-gradient(ellipse at center, transparent 45%, #00000088 100%)"}} />
    </AbsoluteFill>
  );
};

/** Saída suave nos últimos quadros. */
export const useExit = () => {
  const frame = useCurrentFrame();
  const {durationInFrames, fps} = useVideoConfig();
  const length = Math.min(fps * 0.35, durationInFrames * 0.15);
  return interpolate(frame, [durationInFrames - 1 - length, durationInFrames - 1], [1, 0], clamp);
};
