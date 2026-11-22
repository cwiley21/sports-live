import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { LAB_PAUSED_COPY, hasLabErrorCode, labSpecError, type LabSpec, type ParamBound, type RunVisibility } from '../../api/labClient';
import { useCreateRun, useLabCatalog } from '../../hooks/useLab';
import { FeaturePicker } from './FeaturePicker';
import { adminStatus } from '../../api/adminClient';

type Sport = 'nfl' | 'nba';
type Target = 'home_win' | 'home_margin' | 'total_points' | 'player_stat';
type Variant = 'performance' | 'blended';

const TARGETS: { value: Target; label: string }[] = [
  { value: 'home_win', label: 'Home win' },
  { value: 'home_margin', label: 'Home margin' },
  { value: 'total_points', label: 'Total points' },
  { value: 'player_stat', label: 'Player stat' },
];

/** Mirrors PLAYER_STATS in src/lab/spec.py. The server validates again, so a drift only costs a field error. */
const PLAYER_STATS: Record<Sport, string[]> = {
  nba: ['pts', 'reb', 'ast', 'fg3m'],
  nfl: ['pass_yds', 'rush_yds', 'rec_yds', 'rec'],
};

const MODEL_LABEL: Record<string, string> = {
  logistic: 'Logistic regression',
  lightgbm: 'LightGBM',
  linear: 'Linear regression',
  ridge: 'Ridge',
  lasso: 'Lasso',
  elastic_net: 'Elastic net',
};

export const SUBMIT_ERROR_COPY = 'We couldn’t queue this backtest. Check the highlighted fields or try again.';
const OPEN_RUNS_COPY = 'You already have the maximum number of open runs. Wait for one to finish, then try again.';

const CODE_COPY: Record<string, string> = {
  unknown_sport: 'Choose a supported sport.',
  unknown_target: 'Choose a supported target.',
  target_unavailable: 'This target is not available for this sport yet.',
  stat_required: 'Choose a stat for a player target.',
  stat_invalid: 'This stat is not valid for this target and sport.',
  unknown_variant: 'Choose performance or blended.',
  unknown_feature: 'A selected feature is not in the catalog. Reselect your features.',
  feature_sport_mismatch: 'A selected feature belongs to another sport.',
  market_in_performance: 'A performance model cannot use market features.',
  blended_needs_market: 'A blended model needs at least one market feature.',
  duplicate_feature: 'A feature is listed more than once.',
  too_few_features: 'Select at least one feature.',
  too_many_features: 'Too many features are selected.',
  model_type_mismatch: 'This model type does not fit the target.',
  unknown_param: 'A parameter is not allowed for this model type.',
  param_out_of_range: 'This value is outside its allowed range.',
  param_type: 'Enter a valid number.',
  seasons_out_of_range: 'These seasons are outside the allowed range.',
  season_span_too_long: 'The season span is too long.',
};

interface Form {
  sport: Sport;
  target: Target;
  stat: string;
  variant: Variant;
  first: string;
  last: string;
  features: string[];
  modelType: string;
  params: Record<string, string>;
  visibility: RunVisibility;
}

const INITIAL: Form = {
  sport: 'nfl',
  target: 'home_win',
  stat: '',
  variant: 'performance',
  first: '',
  last: '',
  features: [],
  modelType: '',
  params: {},
  visibility: 'private',
};

const FIELD_ORDER = [
  'sport',
  'target',
  'stat',
  'variant',
  'first_test_season',
  'last_season',
  'features',
  'model_type',
];

const idOf = (field: string) => `lab-f-${field.replace(/\./g, '-')}`;
const errId = (field: string) => `lab-e-${field.replace(/\./g, '-')}`;

/** One value per bounded parameter: the given value when present, else the catalog default. */
function fillParams(bounds: Record<string, ParamBound>, given: Record<string, string>): Record<string, string> {
  return Object.fromEntries(
    Object.entries(bounds).map(([k, b]) => [k, Object.prototype.hasOwnProperty.call(given, k) ? given[k] : String(b.default)]),
  );
}

const isTarget = (v: unknown): v is Target => TARGETS.some((t) => t.value === v);

export const PRESET_TARGET_COPY = 'This preset uses a target this page does not support, so it was not applied.';

function isInt(v: string): boolean {
  return /^-?\d+$/.test(v.trim());
}

export function RunBuilder() {
  const qc = useQueryClient();
  const create = useCreateRun();
  const [form, setForm] = useState<Form>(INITIAL);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [reselect, setReselect] = useState<string[]>([]);
  const formRef = useRef(form);
  formRef.current = form;
  const labels = useRef<Map<string, string>>(new Map());
  const inFlight = useRef(false);

  const catalog = useLabCatalog({ sport: form.sport, target: form.target, variant: form.variant });
  const cat = catalog.data;
  const set = (patch: Partial<Form>) => setForm((f) => ({ ...f, ...patch }));

  // Keep selections that are still valid for the new catalog and name the ones that must be reselected.
  useEffect(() => {
    if (!cat) return;
    for (const f of cat.features) labels.current.set(f.key, f.label);
    const cur = formRef.current;
    const valid = new Set(cat.features.map((f) => f.key));
    const kept = cur.features.filter((k) => valid.has(k));
    const dropped: string[] = cur.features.filter((k) => !valid.has(k)).map((k) => labels.current.get(k) ?? k);

    let modelType = cur.modelType;
    if (!cat.model_types.includes(modelType)) {
      if (modelType) dropped.push(`model type ${MODEL_LABEL[modelType] ?? modelType}`);
      modelType = cat.model_types[0] ?? '';
    }
    // Same model type: keep every value already set (a preset may set only some) and fill the rest
    // with defaults. A new model type starts from its defaults.
    const params = fillParams(cat.params[modelType] ?? {}, modelType === cur.modelType ? cur.params : {});

    let first = cur.first;
    if (first === '' || (isInt(first) && Number(first) < cat.seasons.first_test_min)) {
      if (first !== '') dropped.push('first test season');
      first = String(cat.seasons.first_test_min);
    }

    let variant = cur.variant;
    if (variant === 'blended' && !cat.features.some((f) => f.uses_market)) {
      dropped.push('variant (blended needs market data, which is unavailable here)');
      variant = 'performance';
    }

    setForm((f) => ({ ...f, features: kept, modelType, params, first, variant }));
    if (dropped.length) setReselect((r) => [...new Set([...r, ...dropped])]);
  }, [cat]);

  const changeSport = (sport: Sport) => {
    const cur = formRef.current;
    const notes: string[] = [];
    let stat = cur.stat;
    if (cur.target === 'player_stat' && !PLAYER_STATS[sport].includes(stat)) {
      if (stat) notes.push('stat');
      stat = PLAYER_STATS[sport][0];
    }
    setReselect(notes);
    set({ sport, stat });
  };

  const changeTarget = (target: Target) => {
    const cur = formRef.current;
    let stat = cur.stat;
    if (target === 'player_stat' && !PLAYER_STATS[cur.sport].includes(stat)) stat = PLAYER_STATS[cur.sport][0];
    if (target !== 'player_stat') stat = '';
    set({ target, stat });
  };

  const applyPreset = (id: string) => {
    const p = cat?.presets?.find((x) => x.id === id);
    if (!p) return;
    const s = p.spec;
    setReselect([]);
    setErrors({});
    if (!isTarget(s.target)) {
      setSubmitError(PRESET_TARGET_COPY);
      return;
    }
    setSubmitError(null);
    const sport: Sport = s.sport === 'nba' ? 'nba' : 'nfl';
    const variant: Variant = s.variant === 'blended' ? 'blended' : 'performance';
    let params: Record<string, string> = Object.fromEntries(Object.entries(s.params ?? {}).map(([k, v]) => [k, String(v)]));
    // When the preset keeps the current catalog, the catalog effect will not run again, so fill
    // unset parameters with defaults here.
    const cur = formRef.current;
    const bounds = cat?.params[s.model_type];
    if (bounds && cur.sport === sport && cur.target === s.target && cur.variant === variant) {
      params = fillParams(bounds, params);
    }
    set({
      sport,
      target: s.target,
      stat: s.stat ?? '',
      variant,
      first: String(s.first_test_season),
      last: s.last_season ? String(s.last_season) : '',
      features: [...s.features],
      modelType: s.model_type,
      params,
    });
  };

  const toggleFeature = (key: string) =>
    setForm((f) => ({
      ...f,
      features: f.features.includes(key) ? f.features.filter((k) => k !== key) : [...f.features, key],
    }));

  const focusFirstInvalid = (errs: Record<string, string>) => {
    const keys = Object.keys(errs);
    const ordered = [
      ...FIELD_ORDER.filter((k) => keys.includes(k)),
      ...keys.filter((k) => k.startsWith('params.')),
    ];
    const el = ordered.length ? document.getElementById(idOf(ordered[0])) : null;
    // Wait a frame so aria-invalid and the message are in the DOM before focus moves.
    requestAnimationFrame(() => el?.focus());
  };

  const validate = (): Record<string, string> => {
    const errs: Record<string, string> = {};
    if (!cat) return { form: 'The catalog is still loading.' };
    if (form.target === 'player_stat' && !PLAYER_STATS[form.sport].includes(form.stat)) {
      errs.stat = CODE_COPY.stat_required;
    }
    const first = form.first.trim();
    const last = form.last.trim();
    if (!isInt(first)) errs.first_test_season = 'Enter a season year.';
    else if (Number(first) < cat.seasons.first_test_min || Number(first) > cat.seasons.max) {
      errs.first_test_season = `Enter a season from ${cat.seasons.first_test_min} to ${cat.seasons.max}.`;
    }
    if (last !== '') {
      if (!isInt(last)) errs.last_season = 'Enter a season year or leave this blank.';
      else if (isInt(first) && Number(last) < Number(first)) errs.last_season = 'The last season cannot be before the first.';
      else if (Number(last) > cat.seasons.max) errs.last_season = `Enter a season up to ${cat.seasons.max}.`;
      else if (isInt(first) && Number(last) - Number(first) + 1 > cat.seasons.max_span) {
        errs.last_season = `Use at most ${cat.seasons.max_span} seasons.`;
      }
    }
    if (form.features.length < 1) errs.features = CODE_COPY.too_few_features;
    else if (form.features.length > cat.limits.max_features) {
      errs.features = `Select at most ${cat.limits.max_features} features.`;
    } else if (form.variant === 'blended') {
      const market = new Set(cat.features.filter((f) => f.uses_market).map((f) => f.key));
      if (!form.features.some((k) => market.has(k))) errs.features = CODE_COPY.blended_needs_market;
    }
    if (!cat.model_types.includes(form.modelType)) errs.model_type = CODE_COPY.model_type_mismatch;
    for (const [name, b] of Object.entries(cat.params[form.modelType] ?? {})) {
      const raw = (form.params[name] ?? '').trim();
      const n = Number(raw);
      if (raw === '' || !Number.isFinite(n) || (b.type === 'int' && !Number.isInteger(n))) {
        errs[`params.${name}`] = b.type === 'int' ? 'Enter a whole number.' : CODE_COPY.param_type;
      } else if (n < b.min || n > b.max) {
        errs[`params.${name}`] = `Enter a value from ${b.min} to ${b.max}.`;
      }
    }
    return errs;
  };

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (inFlight.current || create.isPending) return;
    const errs = validate();
    if (Object.keys(errs).length) {
      setErrors(errs);
      setSubmitError(SUBMIT_ERROR_COPY);
      focusFirstInvalid(errs);
      return;
    }
    const bounds = cat?.params[form.modelType] ?? {};
    const spec: LabSpec = {
      sport: form.sport,
      target: form.target,
      variant: form.variant,
      features: [...form.features].sort(),
      first_test_season: Number(form.first),
      model_type: form.modelType,
      params: Object.fromEntries(Object.keys(bounds).map((k) => [k, Number(form.params[k])])),
      ...(form.target === 'player_stat' ? { stat: form.stat } : {}),
      ...(form.last.trim() !== '' ? { last_season: Number(form.last) } : {}),
    };
    inFlight.current = true;
    setErrors({});
    setSubmitError(null);
    try {
      const run = await create.mutateAsync({ spec, visibility: form.visibility });
      await qc.refetchQueries({ predicate: (q) => q.queryKey[0] === 'lab' && q.queryKey[2] === 'runs' });
      requestAnimationFrame(() =>
        document.querySelector<HTMLElement>(`[data-run-link="${run.id}"]`)?.focus(),
      );
    } catch (err) {
      // The form is kept as it is so the run can be queued again later.
      if (hasLabErrorCode(err, 'lab_runner_disabled')) {
        setSubmitError(LAB_PAUSED_COPY);
        return;
      }
      if (adminStatus(err) === 429 || hasLabErrorCode(err, 'too_many_open_runs')) {
        setSubmitError(OPEN_RUNS_COPY);
        return;
      }
      const se = labSpecError(err);
      const next: Record<string, string> = {};
      if (se?.field && se.field !== 'spec' && se.field !== 'spec_version') {
        const field = se.field === 'params' ? 'model_type' : se.field;
        next[field] = (se.code && CODE_COPY[se.code]) || 'Check this value.';
      }
      setErrors(next);
      setSubmitError(SUBMIT_ERROR_COPY);
      if (Object.keys(next).length) focusFirstInvalid(next);
    } finally {
      inFlight.current = false;
    }
  };

  const ctl = (field: string) => ({
    id: idOf(field),
    'aria-invalid': errors[field] ? (true as const) : undefined,
    'aria-describedby': errors[field] ? errId(field) : undefined,
  });
  const fieldError = (field: string) =>
    errors[field] ? (
      <p id={errId(field)} className="lab-field__err">
        {errors[field]}
      </p>
    ) : null;

  const bounds = cat?.params[form.modelType] ?? {};
  const pending = create.isPending;

  return (
    <form className="lab-builder" onSubmit={onSubmit} noValidate aria-labelledby="lab-builder-h">
      <h3 id="lab-builder-h" className="lab-h">
        New backtest
      </h3>

      {cat?.presets?.length ? (
        <div className="lab-field">
          <label htmlFor="lab-f-preset">Start from a preset</label>
          <select id="lab-f-preset" value="" onChange={(e) => applyPreset(e.target.value)}>
            <option value="">Choose a preset</option>
            {cat.presets.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
      ) : null}

      <div className="lab-grid">
        <div className="lab-field">
          <label htmlFor={idOf('sport')}>Sport</label>
          <select {...ctl('sport')} value={form.sport} onChange={(e) => changeSport(e.target.value as Sport)}>
            <option value="nfl">NFL</option>
            <option value="nba">NBA</option>
          </select>
          {fieldError('sport')}
        </div>

        <div className="lab-field">
          <label htmlFor={idOf('target')}>Target</label>
          <select {...ctl('target')} value={form.target} onChange={(e) => changeTarget(e.target.value as Target)}>
            {TARGETS.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
          {fieldError('target')}
        </div>

        {form.target === 'player_stat' ? (
          <div className="lab-field">
            <label htmlFor={idOf('stat')}>Stat</label>
            <select {...ctl('stat')} value={form.stat} onChange={(e) => set({ stat: e.target.value })}>
              {PLAYER_STATS[form.sport].map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
            {fieldError('stat')}
          </div>
        ) : null}
      </div>

      <div className="lab-field">
        <label htmlFor={idOf('variant')}>Variant</label>
        <select {...ctl('variant')} value={form.variant} onChange={(e) => set({ variant: e.target.value as Variant })}>
          <option value="performance">Performance (no market data)</option>
          <option value="blended">Blended (adds market features)</option>
        </select>
        {fieldError('variant')}
      </div>

      <div className="lab-grid">
        <div className="lab-field">
          <label htmlFor={idOf('first_test_season')}>First test season</label>
          <input
            {...ctl('first_test_season')}
            type="number"
            inputMode="numeric"
            min={cat?.seasons.first_test_min}
            max={cat?.seasons.max}
            step={1}
            value={form.first}
            onChange={(e) => set({ first: e.target.value })}
          />
          {fieldError('first_test_season')}
        </div>
        <div className="lab-field">
          <label htmlFor={idOf('last_season')}>Last season (optional)</label>
          <input
            {...ctl('last_season')}
            type="number"
            inputMode="numeric"
            min={cat?.seasons.first_test_min}
            max={cat?.seasons.max}
            step={1}
            value={form.last}
            onChange={(e) => set({ last: e.target.value })}
          />
          {cat ? (
            <p className="lab-hint lab-num">At most {cat.seasons.max_span} seasons.</p>
          ) : null}
          {fieldError('last_season')}
        </div>
      </div>

      {reselect.length ? (
        <p className="lab-note" role="status">
          Reselect: {reselect.join(', ')}
        </p>
      ) : null}

      <fieldset className="lab-fieldset">
        <legend>Features</legend>
        {catalog.isPending ? (
          <p className="muted" aria-busy="true">
            Loading features
          </p>
        ) : catalog.isError ? (
          <p className="lab-field__err" role="alert">
            We couldn’t load the feature catalog.{' '}
            <button type="button" className="back-btn" onClick={() => void catalog.refetch()}>
              Try again
            </button>
          </p>
        ) : (
          <FeaturePicker
            id={idOf('features')}
            features={cat?.features ?? []}
            selected={form.features}
            max={cat?.limits.max_features ?? 24}
            invalid={!!errors.features}
            describedBy={errors.features ? errId('features') : undefined}
            onToggle={toggleFeature}
          />
        )}
        {fieldError('features')}
      </fieldset>

      <div className="lab-grid">
        <div className="lab-field">
          <label htmlFor={idOf('model_type')}>Model type</label>
          <select
            {...ctl('model_type')}
            value={form.modelType}
            onChange={(e) => {
              const mt = e.target.value;
              const b = cat?.params[mt] ?? {};
              set({
                modelType: mt,
                params: Object.fromEntries(Object.entries(b).map(([k, v]) => [k, String(v.default)])),
              });
            }}
          >
            {(cat?.model_types ?? []).map((m) => (
              <option key={m} value={m}>
                {MODEL_LABEL[m] ?? m}
              </option>
            ))}
          </select>
          {fieldError('model_type')}
        </div>
        {Object.entries(bounds).map(([name, b]) => {
          const field = `params.${name}`;
          return (
            <div className="lab-field" key={name}>
              <label htmlFor={idOf(field)}>{name}</label>
              <input
                {...ctl(field)}
                type="number"
                inputMode="decimal"
                min={b.min}
                max={b.max}
                step={b.type === 'int' ? 1 : 'any'}
                value={form.params[name] ?? ''}
                onChange={(e) => set({ params: { ...form.params, [name]: e.target.value } })}
              />
              <p className="lab-hint lab-num">
                {b.min} to {b.max}
              </p>
              {fieldError(field)}
            </div>
          );
        })}
      </div>

      <fieldset className="lab-fieldset">
        <legend>Visibility</legend>
        <label className="lab-check lab-check--block">
          <input
            type="radio"
            name="lab-visibility"
            checked={form.visibility === 'private'}
            onChange={() => set({ visibility: 'private' })}
          />
          <span>Private</span>
        </label>
        <label className="lab-check lab-check--block">
          <input
            type="radio"
            name="lab-visibility"
            checked={form.visibility === 'public'}
            onChange={() => set({ visibility: 'public' })}
          />
          <span>Public to analysts</span>
        </label>
        <p className="lab-hint">
          Private runs are visible to you and to admins. Public to analysts exposes the run to analysts and admins.
          Admins can review every run. Publishing a model is a separate admin action.
        </p>
      </fieldset>

      {submitError ? (
        <p className="lab-field__err" role="alert">
          {submitError}
        </p>
      ) : null}
      {errors.form ? (
        <p className="lab-field__err" role="alert">
          {errors.form}
        </p>
      ) : null}

      <button type="submit" className="lab-submit" disabled={pending} aria-busy={pending}>
        {pending ? 'Queuing…' : 'Run backtest'}
      </button>
    </form>
  );
}
