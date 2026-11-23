import { useState } from 'react';
import type { Choice } from '../types';

const OTHER = '__other__';

interface Props {
  id: string;
  /** What the setting is, for the typed-ID input's label. */
  label: string;
  /** The stored ID, or '' for none. */
  value: string;
  choices: Choice[];
  /**
   * The text for the empty choice: the default's name, or a prompt such as
   * "Choose an agent Lambda…". The choice with this ID isn't listed again.
   */
  emptyLabel: string;
  /** The ID the empty choice stands for, so it isn't listed twice. */
  emptyId?: unknown;
  /**
   * The list holds every value the registry accepts, so there's no "Other…", and
   * a stored ID that isn't in it is marked "not allowed" rather than "not found".
   */
  closed?: boolean;
  /** How a stored ID that isn't in the list is marked, in place of "not found" or "not allowed". */
  missingLabel?: string;
  disabled: boolean;
  onChange: (value: string) => void;
}

/**
 * A drop-down for a setting that names an AWS resource, showing each by name.
 * A stored ID that's no longer in the list is kept and marked "not found", and
 * "Other…" lets an administrator type an ID the list doesn't have, unless the
 * list is closed.
 */
export default function Lookup({ id, label, value, choices, emptyLabel, emptyId, closed = false, missingLabel,
  disabled, onChange }: Props) {
  const [typing, setTyping] = useState(false);
  const listed = choices.filter(c => c.id !== emptyId);
  const missing = value !== '' && value !== emptyId && !choices.some(c => c.id === value);
  const groups: [string, Choice[]][] = choices.some(c => c.kind)
    ? [['Prompt routers', listed.filter(c => c.kind === 'router')],
       ['Inference profiles', listed.filter(c => c.kind === 'profile')],
       ['Foundation models', listed.filter(c => c.kind !== 'profile' && c.kind !== 'router')]]
    : [['', listed]];

  function choose(next: string) {
    if (next === OTHER) {
      setTyping(true);
      return;
    }
    setTyping(false);
    onChange(next);
  }

  return (
    <>
      <select id={id} value={typing ? OTHER : value === emptyId ? '' : value} disabled={disabled}
        onChange={e => choose(e.target.value)}>
        <option value="">{emptyLabel}</option>
        {missing && <option value={value}>{value} ({missingLabel ?? (closed ? 'not allowed' : 'not found')})</option>}
        {groups.map(([group, items]) => items.length === 0 ? null : group ? (
          <optgroup key={group} label={group}>
            {items.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </optgroup>
        ) : (
          items.map(c => <option key={c.id} value={c.id}>{c.name}</option>)
        ))}
        {!closed && <option value={OTHER}>Other…</option>}
      </select>
      {typing && (
        <input aria-label={`${label} ID`} value={value} disabled={disabled} placeholder="Type the ID"
          onChange={e => onChange(e.target.value)} />
      )}
    </>
  );
}
