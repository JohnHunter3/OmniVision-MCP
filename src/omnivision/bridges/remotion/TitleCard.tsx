import React from "react";
import {AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig} from "remotion";
import {Backdrop, Base, FONT, clamp, fit, useExit, useUnit} from "./common";

export type TitleProps = Base & {title: string; subtitle: string; kicker: string};

export const TitleCard: React.FC<TitleProps> = (p) => {
  const frame = useCurrentFrame();
  const {fps, width, height} = useVideoConfig();
  const u = useUnit();
  const exit = useExit();
  const at = (delay: number) => spring({frame: frame - delay * fps, fps, config: {damping: 200}, durationInFrames: fps * 0.8});
  const margin = width * 0.1;
  const words = p.title.split(/\s+/).filter(Boolean);
  const longest = words.reduce((a, b) => (a.length > b.length ? a : b), "");
  // cabe a maior palavra e o título inteiro em cerca de três linhas
  const size = Math.min(fit(longest, width - margin * 2, 150 * u),
    fit(p.title, (width - margin * 2) * 2.6, 150 * u), height * 0.14);
  const base = words.length * 0.07 + 0.35;
  return (
    <AbsoluteFill style={{fontFamily: FONT, color: "#fff"}}>
      {p.transparent ? null : <Backdrop color={p.background} accent={p.accent} />}
      <AbsoluteFill style={{justifyContent: "center", padding: `0 ${margin}px`, opacity: exit,
        transform: `scale(${interpolate(frame, [0, p.durationInFrames], [1, 1.035], clamp)})`}}>
        {p.kicker ? (
          <div style={{alignSelf: "flex-start", background: p.accent, color: "#10131F", fontWeight: 800,
            fontSize: 34 * u, letterSpacing: 5 * u, textTransform: "uppercase", padding: `${12 * u}px ${26 * u}px`,
            borderRadius: 100, marginBottom: 36 * u, clipPath: `inset(0 ${(1 - at(0)) * 100}% 0 0 round 100px)`}}>
            {p.kicker}
          </div>
        ) : null}
        <div style={{display: "flex", flexWrap: "wrap", columnGap: size * 0.26, fontSize: size, fontWeight: 900,
          lineHeight: 1.08, letterSpacing: -size * 0.02}}>
          {words.map((w, i) => (
            <span key={i} style={{overflow: "hidden", display: "inline-block", padding: `${size * 0.04}px 0 ${size * 0.1}px`,
              marginBottom: -size * 0.08, maxWidth: "100%", overflowWrap: "anywhere"}}>
              <span style={{display: "inline-block", transform: `translateY(${(1 - at(0.15 + i * 0.07)) * 115}%)`,
                textShadow: p.transparent ? "0 4px 24px #000a" : "none"}}>{w}</span>
            </span>
          ))}
        </div>
        <div style={{height: 12 * u, width: 220 * u * at(base), borderRadius: 100, background: p.accent,
          margin: `${38 * u}px 0 ${34 * u}px`}} />
        {p.subtitle ? (
          <div style={{fontSize: 46 * u, fontWeight: 500, lineHeight: 1.38, color: "#E3E7F5", opacity: at(base + 0.15),
            transform: `translateY(${(1 - at(base + 0.15)) * 40 * u}px)`, overflowWrap: "anywhere",
            textShadow: p.transparent ? "0 3px 18px #000c" : "none"}}>
            {p.subtitle}
          </div>
        ) : null}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
