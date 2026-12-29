import React from 'react';
import { FolderPlus, Plus, Trash2, X } from 'lucide-react';
import type { VisualConditionItem, VisualFilterGroup } from '../types';

export interface QueryFieldOption {
  key: string;
  label: string;
  type: 'text' | 'number' | 'date' | string;
  operators?: string[];
}

export function inferOperatorsForType(colType: string): string[] {
  const t = (colType || '').toUpperCase();
  if (t.includes('INT') || t.includes('REAL') || t.includes('NUM') || t.includes('FLOAT')) {
    return ['equals', 'greater than', 'less than', 'greater or equal', 'less or equal', 'not equals', 'between', 'is empty', 'is not empty'];
  }
  return ['contains', 'equals', 'starts with', 'ends with', 'not contains', 'not equals', 'is empty', 'is not empty'];
}

let _uidSeq = 1;
function nextUid(prefix: string): string {
  _uidSeq += 1;
  return `${prefix}${Date.now().toString(36)}_${_uidSeq}`;
}

export function createEmptyCondition(fields: QueryFieldOption[]): VisualConditionItem {
  const first = fields[0];
  const ops = first?.operators?.length ? first.operators : inferOperatorsForType(first?.type || 'text');
  return {
    _type: 'condition',
    id: nextUid('c_'),
    joiner: 'AND',
    field: first?.key || '',
    operator: ops[0] || 'contains',
    value: '',
    value2: '',
    rhs_type: 'value',
  };
}

export function createEmptyGroup(fields: QueryFieldOption[], joiner: 'AND' | 'OR' = 'AND'): VisualFilterGroup {
  return {
    _type: 'group',
    id: nextUid('g_'),
    joiner,
    items: fields.length > 0 ? [createEmptyCondition(fields)] : [],
  };
}

function escapeSqlStr(v: string): string {
  return `'${String(v).replace(/'/g, "''")}'`;
}

function compileGroupToSql(group: VisualFilterGroup, fieldMap: Map<string, QueryFieldOption>): string {
  if (!group.items || group.items.length === 0) return '';
  const parts: string[] = [];
  for (const item of group.items) {
    if (item._type === 'group') {
      const sub = compileGroupToSql(item, fieldMap);
      if (sub) parts.push(`(${sub})`);
      continue;
    }
    const meta = fieldMap.get(item.field);
    if (!item.field || !item.operator) continue;
    const fld = `"${item.field.replace(/"/g, '""')}"`;
    const op = item.operator.toLowerCase();
    const val1 = item.value ?? '';
    const val2 = item.value2 ?? '';
    const isNum =
      meta &&
      (meta.type.toUpperCase().includes('INT') ||
        meta.type.toUpperCase().includes('REAL') ||
        meta.type.toUpperCase().includes('NUM'));

    if (op === 'is empty') {
      parts.push(`(${fld} IS NULL OR CAST(${fld} AS TEXT) = '')`);
    } else if (op === 'is not empty') {
      parts.push(`(${fld} IS NOT NULL AND CAST(${fld} AS TEXT) != '')`);
    } else if (item.rhs_type === 'column' && val1) {
      const rCol = `"${val1.replace(/"/g, '""')}"`;
      if (op === 'contains') parts.push(`LOWER(CAST(${fld} AS TEXT)) LIKE '%' || LOWER(CAST(${rCol} AS TEXT)) || '%'`);
      else if (op === 'not contains') parts.push(`LOWER(CAST(${fld} AS TEXT)) NOT LIKE '%' || LOWER(CAST(${rCol} AS TEXT)) || '%'`);
      else if (op === 'starts with') parts.push(`LOWER(CAST(${fld} AS TEXT)) LIKE LOWER(CAST(${rCol} AS TEXT)) || '%'`);
      else if (op === 'ends with') parts.push(`LOWER(CAST(${fld} AS TEXT)) LIKE '%' || LOWER(CAST(${rCol} AS TEXT))`);
      else if (op === 'not equals') parts.push(`${fld} != ${rCol}`);
      else if (op === 'greater than') parts.push(`${fld} > ${rCol}`);
      else if (op === 'less than') parts.push(`${fld} < ${rCol}`);
      else if (op === 'greater or equal') parts.push(`${fld} >= ${rCol}`);
      else if (op === 'less or equal') parts.push(`${fld} <= ${rCol}`);
      else parts.push(`${fld} = ${rCol}`);
    } else {
      const lit = (s: string) => (isNum && s !== '' && !Number.isNaN(Number(s)) ? String(Number(s)) : escapeSqlStr(s));
      if (op === 'between') {
        parts.push(`${fld} BETWEEN ${lit(val1)} AND ${lit(val2)}`);
      } else if (op === 'contains') {
        parts.push(`LOWER(CAST(${fld} AS TEXT)) LIKE ${escapeSqlStr(`%${val1.toLowerCase()}%`)}`);
      } else if (op === 'not contains') {
        parts.push(`LOWER(CAST(${fld} AS TEXT)) NOT LIKE ${escapeSqlStr(`%${val1.toLowerCase()}%`)}`);
      } else if (op === 'starts with') {
        parts.push(`LOWER(CAST(${fld} AS TEXT)) LIKE ${escapeSqlStr(`${val1.toLowerCase()}%`)}`);
      } else if (op === 'ends with') {
        parts.push(`LOWER(CAST(${fld} AS TEXT)) LIKE ${escapeSqlStr(`%${val1.toLowerCase()}`)}`);
      } else if (op === 'equals' || op === '=') {
        parts.push(`${fld} = ${lit(val1)}`);
      } else if (op === 'not equals' || op === '!=') {
        parts.push(`${fld} != ${lit(val1)}`);
      } else if (op === 'greater than' || op === '>') {
        parts.push(`${fld} > ${lit(val1)}`);
      } else if (op === 'less than' || op === '<') {
        parts.push(`${fld} < ${lit(val1)}`);
      } else if (op === 'greater or equal' || op === '>=') {
        parts.push(`${fld} >= ${lit(val1)}`);
      } else if (op === 'less or equal' || op === '<=') {
        parts.push(`${fld} <= ${lit(val1)}`);
      }
    }
  }
  return parts.join(` ${group.joiner || 'AND'} `);
}

export function visualGroupsToSqlWhere(groups: VisualFilterGroup[], fields: QueryFieldOption[]): string {
  const fmap = new Map(fields.map((f) => [f.key, f]));
  const top: string[] = [];
  for (const g of groups) {
    const s = compileGroupToSql(g, fmap);
    if (s) top.push(`(${s})`);
  }
  return top.join(' OR ');
}

interface VisualQueryBuilderProps {
  fields: QueryFieldOption[];
  groups: VisualFilterGroup[];
  onChange: (groups: VisualFilterGroup[]) => void;
  title?: string;
}

export const VisualQueryBuilder: React.FC<VisualQueryBuilderProps> = ({
  fields,
  groups,
  onChange,
  title = 'Filter Conditions (Nested AND / OR)',
}) => {
  const fieldMap = new Map(fields.map((f) => [f.key, f]));

  const updateGroupById = (
    list: VisualFilterGroup[],
    targetId: string,
    updater: (g: VisualFilterGroup) => VisualFilterGroup | null
  ): VisualFilterGroup[] => {
    const next: VisualFilterGroup[] = [];
    for (const g of list) {
      if (g.id === targetId) {
        const res = updater(g);
        if (res) next.push(res);
      } else {
        const updatedItems: Array<VisualConditionItem | VisualFilterGroup> = [];
        for (const it of g.items) {
          if (it._type === 'group') {
            const subRes = updateGroupById([it], targetId, updater);
            updatedItems.push(...subRes);
          } else {
            updatedItems.push(it);
          }
        }
        next.push({ ...g, items: updatedItems });
      }
    }
    return next;
  };

  const renderGroupBox = (
    group: VisualFilterGroup,
    index: number,
    isTopLevel: boolean,
    parentGroupId?: string
  ) => (
    <div
      key={group.id}
      className="rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50/70 dark:bg-zinc-950/60 p-2.5 space-y-2"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          {(index > 0 || !isTopLevel) && (
            <button
              type="button"
              onClick={() => {
                if (isTopLevel) {
                  onChange(
                    groups.map((g) =>
                      g.id === group.id ? { ...g, joiner: g.joiner === 'AND' ? 'OR' : 'AND' } : g
                    )
                  );
                } else if (parentGroupId) {
                  onChange(
                    updateGroupById(groups, parentGroupId, (pg) => ({
                      ...pg,
                      items: pg.items.map((it) =>
                        it.id === group.id ? { ...it, joiner: it.joiner === 'AND' ? 'OR' : 'AND' } : it
                      ),
                    }))
                  );
                }
              }}
              className={`px-1.5 py-0.5 rounded text-[10px] font-bold tracking-wide border transition-colors ${
                group.joiner === 'AND'
                  ? 'bg-zinc-900 text-white border-zinc-900 dark:bg-zinc-100 dark:text-zinc-900 dark:border-zinc-100'
                  : 'bg-white text-zinc-700 border-zinc-300 dark:bg-zinc-900 dark:text-zinc-300 dark:border-zinc-700'
              }`}
              title="Click to toggle AND / OR"
            >
              {group.joiner}
            </button>
          )}
          <span className="text-[10px] font-semibold uppercase tracking-wider text-zinc-400">
            Group
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={fields.length === 0}
            onClick={() =>
              onChange(
                updateGroupById(groups, group.id, (g) => ({
                  ...g,
                  items: [...g.items, createEmptyCondition(fields)],
                }))
              )
            }
            className="inline-flex items-center gap-0.5 text-[11px] font-medium text-zinc-700 dark:text-zinc-200 hover:underline disabled:opacity-40"
          >
            <Plus className="w-3 h-3" />
            Condition
          </button>
          <button
            type="button"
            disabled={fields.length === 0}
            onClick={() =>
              onChange(
                updateGroupById(groups, group.id, (g) => ({
                  ...g,
                  items: [...g.items, createEmptyGroup(fields, 'AND')],
                }))
              )
            }
            className="inline-flex items-center gap-0.5 text-[11px] font-medium text-blue-600 dark:text-blue-400 hover:underline disabled:opacity-40"
          >
            <FolderPlus className="w-3 h-3" />
            Sub-group
          </button>
          <button
            type="button"
            onClick={() => onChange(updateGroupById(groups, group.id, () => null))}
            className="p-0.5 text-zinc-400 hover:text-red-600 dark:hover:text-red-400"
            title="Remove group"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      <div className="space-y-2 pl-1">
        {group.items.map((item, ii) => {
          if (item._type === 'group') {
            return renderGroupBox(item, ii, false, group.id);
          }

          const meta = fieldMap.get(item.field);
          const ops = meta?.operators?.length ? meta.operators : inferOperatorsForType(meta?.type || 'text');
          const hideValues = item.operator === 'is empty' || item.operator === 'is not empty';

          const patchCond = (patch: Partial<VisualConditionItem>) =>
            onChange(
              updateGroupById(groups, group.id, (g) => ({
                ...g,
                items: g.items.map((it) => (it.id === item.id && it._type === 'condition' ? { ...it, ...patch } : it)),
              }))
            );

          return (
            <div
              key={item.id}
              className="flex flex-wrap items-center gap-1.5 bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-md p-1.5"
            >
              {ii > 0 && (
                <button
                  type="button"
                  onClick={() => patchCond({ joiner: item.joiner === 'AND' ? 'OR' : 'AND' })}
                  className={`px-1.5 py-0.5 rounded text-[10px] font-bold border ${
                    item.joiner === 'AND'
                      ? 'bg-zinc-900 text-white border-zinc-900 dark:bg-zinc-100 dark:text-zinc-900 dark:border-zinc-100'
                      : 'bg-zinc-100 text-zinc-700 border-zinc-300 dark:bg-zinc-800 dark:text-zinc-300 dark:border-zinc-700'
                  }`}
                  title="Toggle AND / OR"
                >
                  {item.joiner}
                </button>
              )}

              <select
                value={item.field}
                onChange={(e) => {
                  const newKey = e.target.value;
                  const nm = fieldMap.get(newKey);
                  const nOps = nm?.operators?.length ? nm.operators : inferOperatorsForType(nm?.type || 'text');
                  patchCond({
                    field: newKey,
                    operator: nOps.includes(item.operator) ? item.operator : nOps[0] || 'contains',
                  });
                }}
                className="px-2 py-1 rounded border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs min-w-[140px]"
              >
                {fields.map((f) => (
                  <option key={f.key} value={f.key}>
                    {f.label}
                  </option>
                ))}
              </select>

              <select
                value={item.operator}
                onChange={(e) => patchCond({ operator: e.target.value })}
                className="px-2 py-1 rounded border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
              >
                {ops.map((op) => (
                  <option key={op} value={op}>
                    {op}
                  </option>
                ))}
              </select>

              {!hideValues && (
                <>
                  <button
                    type="button"
                    onClick={() =>
                      patchCond({
                        rhs_type: item.rhs_type === 'column' ? 'value' : 'column',
                        value: '',
                        value2: '',
                      })
                    }
                    className="px-1.5 py-1 rounded border border-zinc-200 dark:border-zinc-700 text-[10px] font-medium text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                    title="Switch between typing a value or comparing against another column"
                  >
                    {item.rhs_type === 'column' ? 'Col' : 'Val'}
                  </button>

                  {item.rhs_type === 'column' ? (
                    <select
                      value={item.value}
                      onChange={(e) => patchCond({ value: e.target.value })}
                      className="flex-1 min-w-[130px] px-2 py-1 rounded border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
                    >
                      <option value="">— Target column —</option>
                      {fields.map((f) => (
                        <option key={f.key} value={f.key}>
                          {f.label}
                        </option>
                      ))}
                    </select>
                  ) : item.operator === 'between' ? (
                    <div className="flex items-center gap-1 flex-1 min-w-[170px]">
                      <input
                        type={meta?.type === 'number' ? 'number' : 'text'}
                        value={item.value}
                        onChange={(e) => patchCond({ value: e.target.value })}
                        placeholder="From…"
                        className="w-full px-2 py-1 rounded border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
                      />
                      <span className="text-[10px] text-zinc-400">–</span>
                      <input
                        type={meta?.type === 'number' ? 'number' : 'text'}
                        value={item.value2}
                        onChange={(e) => patchCond({ value2: e.target.value })}
                        placeholder="To…"
                        className="w-full px-2 py-1 rounded border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
                      />
                    </div>
                  ) : (
                    <input
                      type={meta?.type === 'number' ? 'number' : 'text'}
                      value={item.value}
                      onChange={(e) => patchCond({ value: e.target.value })}
                      placeholder="Value…"
                      className="flex-1 min-w-[130px] px-2 py-1 rounded border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
                    />
                  )}
                </>
              )}

              <button
                type="button"
                onClick={() =>
                  onChange(
                    updateGroupById(groups, group.id, (g) => ({
                      ...g,
                      items: g.items.filter((it) => it.id !== item.id),
                    }))
                  )
                }
                className="p-1 text-zinc-400 hover:text-red-600 dark:hover:text-red-400 ml-auto"
                title="Remove condition"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
          {title}
        </span>
        <div className="flex items-center gap-2">
          {groups.length > 0 && (
            <button
              type="button"
              onClick={() => onChange([])}
              className="text-[11px] text-zinc-500 hover:text-red-600 dark:hover:text-red-400"
            >
              Clear All
            </button>
          )}
          <button
            type="button"
            disabled={fields.length === 0}
            onClick={() => onChange([...groups, createEmptyGroup(fields, groups.length > 0 ? 'OR' : 'AND')])}
            className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-medium border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-40"
          >
            <Plus className="w-3 h-3" />
            Add Filter Group
          </button>
        </div>
      </div>

      {groups.length === 0 ? (
        <div className="text-xs text-zinc-400 py-2 px-3 rounded-lg border border-dashed border-zinc-200 dark:border-zinc-800">
          No filters applied — all matching rows will be returned. Click &ldquo;Add Filter Group&rdquo; to narrow results.
        </div>
      ) : (
        <div className="space-y-2">{groups.map((g, i) => renderGroupBox(g, i, true))}</div>
      )}
    </div>
  );
};
