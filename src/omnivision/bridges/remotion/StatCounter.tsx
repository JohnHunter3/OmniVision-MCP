import React from "react";
import {AbsoluteFill, Easing, interpolate, spring, useCurrentFrame, useVideoConfig} from "remotion";
import {Backdrop, Base, FONT, clamp, fit, useExit, useUnit} from "./common";

export type StatProps = Base & {
  value: number; from: number; max: number; decimals: number;
  label: string; prefix: string; suffix: string; caption: string;
};

export const StatCounter: React.FC<StatProps> = (p) => {
  const frame = useCurrentFrame();
  const {fps, width} = useVideoConfig();
  const u = useUnit();
  const exit = useExit();
  const begin = Math.min(fps * 0.2, p.durationInFrames * 0.1);
  const end = Math.max(begin + 1, Math.min(p.durationInFrames * 0.65, fps * 2.4));
  const progress = interpolate(frame, [begin, end], [0, 1], {...clamp, easing: Easing.out(Easing.cubic)});
  const current = p.from + (p.value - p.from) * progress;
  const format = (n: number) => p.prefix + n.toLocaleString("pt-BR", {
    minimumFractionDigits: p.decimals, maximumFractionDigits: p.decimals}) + p.suffix;
  const max = p.max || Math.max(Math.abs(p.value), Math.abs(p.from), 1);
  const ratio = Math.min(1, Math.max(0, Math.abs(current) / max));
  const inner = Math.min(width * 0.84, 1500 * u);
  // tamanho fixado pelo texto mais largo, para o número não "respirar" durante a contagem
  const size = Math.min(fit(format(p.value), inner * 0.92, 250 * u), fit(format(p.from), inner * 0.92, 250 * u));
  const enter = spring({frame, fps, config: {damping: 200}});
  const done = spring({frame: frame - end, fps, config: {damping: 9, mass: 0.6}});
  const bump = frame >= end ? Math.sin(Math.min(1, done) * Math.PI) * 0.06 : 0;
  return (
    <AbsoluteFill style={{fontFamily: FONT, color: "#fff"}}>
      {p.transparent ? null : <Backdrop color={p.background} accent={p.accent} />}
      <AbsoluteFill style={{alignItems: "center", justifyContent: "center", opacity: exit * enter}}>
        <div style={{width: inner, textAlign: "center", transform: `translateY(${(1 - enter) * 60 * u}px)`,
          textShadow: p.transparent ? "0 4px 22px #000c" : "none"}}>
          <div style={{fontSize: 44 * u, fontWeight: 700, letterSpacing: 6 * u, textTransform: "uppercase",
            color: "#C9D0EA", overflowWrap: "anywhere"}}>{p.label}</div>
          <div style={{fontSize: size, fontWeight: 900, lineHeight: 1.25, fontVariantNumeric: "tabular-nums",
            whiteSpace: "pre", letterSpacing: -size * 0.02, transform: `scale(${1 + bump})`}}>{format(current)}</div>
          <div style={{height: 34 * u, borderRadius: 100, background: "#ffffff1f", overflow: "hidden", marginTop: 14 * u,
            border: `${2 * u}px solid #ffffff22`}}>
            <div style={{height: "100%", width: `${ratio * 100}%`, borderRadius: 100,
              background: `linear-gradient(90deg, ${p.accent}88, ${p.accent})`, boxShadow: `0 0 ${36 * u}px ${p.accent}`}} />
          </div>
          <div style={{display: "flex", justifyContent: "space-between", fontSize: 28 * u, fontWeight: 600,
            color: "#8D96B8", marginTop: 16 * u}}>
            <span>{format(0)}</span><span>{format(max)}</span>
          </div>
          {p.caption ? (
            <div style={{fontSize: 40 * u, fontWeight: 500, lineHeight: 1.4, color: "#E3E7F5", marginTop: 60 * u,
              overflowWrap: "anywhere", opacity: interpolate(frame, [end * 0.25, end * 0.65], [0, 1], clamp)}}>{p.caption}</div>
          ) : null}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
