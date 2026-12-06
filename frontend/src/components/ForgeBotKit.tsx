import React from 'react';

export type MarkedCodeKind = '' | 'good' | 'bad' | 'remark';

export interface MarkedCodeRow {
  code: string;
  note: string;
  kind: MarkedCodeKind;
}

export interface PillOption {
  id: string;
  label: string;
}

export function BrandMark() {
  return (
    <svg width="30" height="32" viewBox="0 0 28 30" aria-hidden="true">
      <polygon points="2,8 14,2 26,8 14,14" fill="#3A7194" />
      <polygon points="2,8 14,14 14,28 2,22" fill="#003D5C" />
      <polygon points="14,14 26,8 26,22 14,28" fill="#002438" />
      <polygon points="4,13 12,17 12,20 4,16" fill="#FF6600" />
    </svg>
  );
}

export function Bot({
  variant,
  eyes = 'default',
  pen = 'none',
  showShadow = false,
  bobDelay,
  width,
  height,
  label,
  className,
  style,
}: {
  variant: 'forge' | 'teacher' | 'student';
  eyes?: 'default' | 'look' | 'look-left' | 'happy' | 'dots' | 'side';
  pen?: 'none' | 'right' | 'left';
  showShadow?: boolean;
  bobDelay?: string;
  width?: number;
  height?: number;
  label: string;
  className?: string;
  style?: React.CSSProperties;
}) {
  if (variant === 'forge') {
    return (
      <svg
        role="img"
        aria-label={label}
        width={width ?? 138}
        height={height ?? 172}
        viewBox="0 0 120 150"
        className={className}
        style={style}
      >
        <ellipse className="fb-a-shade" cx="60" cy="142" rx="30" ry="6" fill="#E3DED2" />
        <g className="fb-a-bob" style={bobDelay ? { animationDelay: bobDelay } : undefined}>
          <line x1="60" y1="20" x2="60" y2="7" stroke="#003D5C" strokeWidth="3" strokeLinecap="round" />
          <circle cx="60" cy="6" r="5" fill="#FF6600" />
          <polygon points="24,32 60,18 96,32 60,46" fill="#3A7194" />
          <polygon points="24,32 60,46 60,88 24,74" fill="#003D5C" />
          <polygon points="60,46 96,32 96,74 60,88" fill="#002438" />
          <polygon points="29,46 55,56 55,69 29,59" fill="#FF6600" />
          <g className={eyes === 'look' ? 'fb-a-look' : undefined}>
            <circle cx="37" cy="53" r="3.2" fill="#071C28" />
            <circle cx="47" cy="57" r="3.2" fill="#071C28" />
          </g>
          <polygon points="36,95 60,104 60,128 36,119" fill="#003D5C" />
          <polygon points="60,104 84,95 84,119 60,128" fill="#002438" />
          <circle cx="47" cy="112" r="3" fill="#FF6600" />
        </g>
      </svg>
    );
  }

  if (variant === 'teacher') {
    const leftPupilX = eyes === 'look-left' ? 35 : 37;
    const rightPupilX = eyes === 'look-left' ? 50 : 52;
    return (
      <svg
        role="img"
        aria-label={label}
        width={width ?? 138}
        height={height ?? 172}
        viewBox="0 0 120 150"
        className={className}
        style={style}
      >
        {showShadow ? (
          <ellipse className="fb-a-shade" cx="60" cy="142" rx="30" ry="6" fill="#E3DED2" />
        ) : null}
        <g
          className="fb-a-bob"
          stroke="#003D5C"
          strokeWidth="2.2"
          strokeLinejoin="round"
          style={bobDelay ? { animationDelay: bobDelay } : undefined}
        >
          <polygon points="24,32 60,18 96,32 60,46" fill="#FFFFFF" />
          <polygon points="24,32 60,46 60,88 24,74" fill="#EFEBE2" />
          <polygon points="60,46 96,32 96,74 60,88" fill="#DCD5C7" />
          <polygon points="22,22 60,8 98,22 60,36" fill="#071C28" stroke="#071C28" />
          <path d="M60 22L92 24L92 40" fill="none" stroke="#FF6600" strokeWidth="2.5" />
          <circle cx="92" cy="42" r="3.5" fill="#FF6600" stroke="none" />
          <circle cx="36" cy="55" r="7" fill="#FFFFFF" />
          <circle cx="51" cy="61" r="7" fill="#FFFFFF" />
          {pen === 'right' ? <line x1="43" y1="57" x2="44" y2="58" /> : null}
          <circle cx={leftPupilX} cy="56" r="2.4" fill="#071C28" stroke="none" />
          <circle cx={rightPupilX} cy="62" r="2.4" fill="#071C28" stroke="none" />
          <polygon points="36,95 60,104 60,128 36,119" fill="#EFEBE2" />
          <polygon points="60,104 84,95 84,119 60,128" fill="#DCD5C7" />
          {pen === 'right' ? (
            <line x1="80" y1="118" x2="104" y2="92" stroke="#FF6600" strokeWidth="6" strokeLinecap="round" />
          ) : null}
          {pen === 'left' ? (
            <line x1="20" y1="122" x2="40" y2="100" stroke="#FF6600" strokeWidth="6" strokeLinecap="round" />
          ) : null}
        </g>
      </svg>
    );
  }

  return (
    <svg
      role="img"
      aria-label={label}
      width={width ?? 86}
      height={height ?? 106}
      viewBox="0 0 120 150"
      className={className}
      style={style}
    >
      <g className="fb-a-bob" style={bobDelay ? { animationDelay: bobDelay } : undefined}>
        <line x1="60" y1="20" x2="60" y2="6" stroke="#003D5C" strokeWidth="3" />
        <circle cx="60" cy="6" r="4.5" fill="#3A7194" />
        <polygon points="24,34 60,20 96,34 60,48" fill="#3A7194" />
        <polygon points="24,34 60,48 60,90 24,76" fill="#003D5C" />
        <polygon points="60,48 96,34 96,76 60,90" fill="#002438" />
        {eyes === 'happy' ? (
          <path
            d="M31 60q5-6 10 0M45 66q5-6 10 0"
            stroke="#FFFFFF"
            strokeWidth="3"
            fill="none"
            strokeLinecap="round"
          />
        ) : eyes === 'side' ? (
          <g>
            <rect x="30" y="56" width="11" height="4" rx="2" fill="#FFFFFF" />
            <rect x="44" y="62" width="11" height="4" rx="2" fill="#FFFFFF" />
          </g>
        ) : (
          <g>
            <circle cx="36" cy="58" r="4" fill="#FFFFFF" />
            <circle cx="50" cy="64" r="4" fill="#FFFFFF" />
          </g>
        )}
        <polygon points="36,97 60,106 60,130 36,121" fill="#003D5C" />
        <polygon points="60,106 84,97 84,121 60,130" fill="#002438" />
        <polygon points="36,97 60,88 84,97 60,106" fill="#3A7194" />
      </g>
    </svg>
  );
}

export function Bubble({
  children,
  className = '',
  ariaLive,
}: {
  children: React.ReactNode;
  className?: string;
  ariaLive?: 'off' | 'polite';
}) {
  return (
    <div className={`fb-bubble fb-a-rise ${className}`.trim()} aria-live={ariaLive}>
      {children}
    </div>
  );
}

export function PillGroup({
  label,
  items,
  selected,
  onPick,
  className = '',
}: {
  label: string;
  items: PillOption[];
  selected: string;
  onPick: (id: string) => void;
  className?: string;
}) {
  return (
    <div className={`fb-pills ${className}`.trim()} role="group" aria-label={label}>
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          className="fb-pill"
          aria-pressed={item.id === selected}
          onClick={() => onPick(item.id)}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}

const MARK_META: Record<Exclude<MarkedCodeKind, ''>, { glyph: string; spoken: string }> = {
  good: { glyph: '\u2713', spoken: 'Good: ' },
  bad: { glyph: '\u2717', spoken: 'Problem: ' },
  remark: { glyph: '\u2717', spoken: 'Note: ' },
};

export function MarkedCode({
  rows,
  firstDelay,
  stepDelay,
  onInk = false,
}: {
  rows: MarkedCodeRow[];
  firstDelay: number;
  stepDelay: number;
  onInk?: boolean;
}) {
  let noted = 0;

  return (
    <div className={onInk ? 'fb-on-ink' : undefined}>
      {rows.map((row, index) => {
        const trimmed = row.code.trimStart();
        const indent = row.code.slice(0, row.code.length - trimmed.length);
        const delay = `${(firstDelay + stepDelay * noted).toFixed(2)}s`;
        const meta = row.kind ? MARK_META[row.kind] : null;
        if (row.kind) {
          noted += 1;
        }
        return (
          <div key={index} className="fb-mark-row">
            <span className="fb-mark-row__code">
              {indent}
              <span className="fb-mark-row__text">
                {trimmed}
                {row.kind === 'bad' ? (
                  <span
                    className="fb-mark-row__strike fb-a-strike"
                    style={{ animationDelay: delay }}
                    aria-hidden="true"
                  />
                ) : null}
              </span>
            </span>
            {meta ? (
              <span
                className={`fb-note fb-a-rise fb-note--${row.kind}`}
                style={{ animationDelay: delay }}
              >
                <span className="fb-note__mark" aria-hidden="true">
                  {meta.glyph}
                </span>
                <span className="fb-sr-only">{meta.spoken}</span>
                {row.note}
              </span>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

export function Ribbon() {
  return (
    <svg
      className="fb-a-pop"
      role="img"
      aria-label="Top of the class"
      width="42"
      height="48"
      viewBox="0 0 40 46"
    >
      <polygon points="11,22 6,46 14,40 20,46 20,24" fill="#FF6600" />
      <polygon points="29,22 34,46 26,40 20,46 20,24" fill="#FF6600" />
      <circle cx="20" cy="17" r="16" fill="#FF6600" />
      <circle cx="20" cy="17" r="10" fill="#F7F5F0" />
      <text
        x="20"
        y="22"
        textAnchor="middle"
        fontFamily="Space Grotesk, sans-serif"
        fontWeight="700"
        fontSize="14"
        fill="#071C28"
      >
        1
      </text>
    </svg>
  );
}

export function CheckTick() {
  return (
    <svg className="fb-a-rise" width="22" height="22" viewBox="0 0 20 20" role="img" aria-label="read">
      <circle cx="10" cy="10" r="10" fill="#003D5C" />
      <path d="M5.5 10.3l3 3 6-6.6" stroke="#FFFFFF" strokeWidth="2.2" fill="none" />
    </svg>
  );
}
