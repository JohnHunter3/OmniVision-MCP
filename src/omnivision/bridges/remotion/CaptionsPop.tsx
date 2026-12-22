import React from "react";
import {AbsoluteFill, spring, useCurrentFrame, useVideoConfig} from "remotion";
import {Backdrop, Base, FONT, fit, useUnit} from "./common";

type Word = {w: string; start: number; end: number};
type Block = {start: number; end: number; words: Word[]; lines: number[]};
export type CaptionsProps = Base & {blocks: Block[]; color: string; position: number; uppercase: boolean};

export const CaptionsPop: React.FC<CaptionsProps> = (p) => {
  const frame = useCurrentFrame();
  const {fps, width, height} = useVideoConfig();
  const u = useUnit();
  const t = frame / fps;
  const block = p.blocks.find((b) => t >= b.start && t < b.end);
  const show = (s: string) => (p.uppercase ? s.toLocaleUpperCase("pt-BR") : s);

  let content = null;
  if (block) {
    const edges = [0, ...block.lines, block.words.length];
    const lines = edges.slice(0, -1).map((a, i) => block.words.slice(a, edges[i + 1]));
    // um só tamanho para o bloco, para as linhas não saltarem
    const size = Math.min(...lines.map((l) => fit(l.map((w) => show(w.w)).join("  "), width * 0.8, 112 * u)));
    const enter = spring({frame: frame - Math.round(block.start * fps), fps, config: {damping: 14, mass: 0.5}});
    let index = 0;
    content = (
      <div style={{position: "absolute", width, top: height * p.position, textAlign: "center",
        transform: `translateY(-50%) translateY(${(1 - enter) * 50 * u}px) scale(${0.86 + enter * 0.14})`,
        opacity: Math.min(1, enter * 1.6)}}>
        {lines.map((line, n) => (
          <div key={n} style={{display: "flex", justifyContent: "center", gap: size * 0.4, lineHeight: 1.34, whiteSpace: "pre"}}>
            {line.map((word) => {
              const i = index++;
              const next = block.words[i + 1];
              const active = t >= word.start && t < (next ? next.start : block.end);
              const said = t >= word.start;
              const pop = spring({frame: frame - Math.round(word.start * fps), fps, config: {damping: 11, mass: 0.4}});
              return (
                <span key={i} style={{position: "relative", display: "inline-block",
                  transform: active ? `scale(${1 + 0.08 * pop}) rotate(${-1.6 * pop}deg)` : "none",
                  zIndex: active ? 2 : 1}}>
                  {active ? <span style={{position: "absolute", left: -size * 0.12, right: -size * 0.12, top: size * 0.08,
                    bottom: size * 0.06, borderRadius: size * 0.18, background: p.accent,
                    transform: `scale(${0.7 + 0.3 * pop})`, boxShadow: `0 ${8 * u}px ${30 * u}px ${p.accent}66`}} /> : null}
                  <span style={{position: "relative", color: active ? "#10131F" : p.color, opacity: said ? 1 : 0.5,
                    WebkitTextStroke: active ? "0" : `${size * 0.11}px #0A0C14`, paintOrder: "stroke fill",
                    textShadow: active ? "none" : `0 ${size * 0.07}px ${size * 0.2}px #000000aa`, fontSize: size}}>
                    {show(word.w)}
                  </span>
                </span>
              );
            })}
          </div>
        ))}
      </div>
    );
  }
  return (
    <AbsoluteFill style={{fontFamily: FONT, fontWeight: 900}}>
      {p.transparent ? null : <Backdrop color={p.background} accent={p.accent} />}
      {content}
    </AbsoluteFill>
  );
};
