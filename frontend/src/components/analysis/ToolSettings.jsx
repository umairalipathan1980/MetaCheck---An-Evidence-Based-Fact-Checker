import { useEffect, useMemo, useState } from 'react'

import { Button } from '../ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '../ui/card'
import { Input } from '../ui/input'
import { postReloadSettings } from '../../lib/api'
import { cn } from '../../lib/utils'

// Most results asked from each evidence source per claim (same as the backend)
const MAX_SOURCE_RESULTS = 10

function ModeSettingsTable({ modeLabel, values, ranges, onChange, disabled = false }) {
  return (
    <Card className="border-slate-200">
      <CardHeader>
        <CardTitle className="text-base">{modeLabel} mode</CardTitle>
      </CardHeader>
      <CardContent>
        <div className="overflow-x-auto rounded-xl border border-slate-200">
          <table className="w-full min-w-[760px] border-collapse text-left text-sm">
            <thead className="bg-slate-50 text-slate-900">
              <tr>
                <th className="border-b border-slate-200 px-3 py-2 font-semibold">Category</th>
                <th className="border-b border-slate-200 px-3 py-2 font-semibold">Setting</th>
                <th className="border-b border-slate-200 px-3 py-2 font-semibold">Value</th>
                <th className="border-b border-slate-200 px-3 py-2 font-semibold">Allowed range/options</th>
              </tr>
            </thead>
            <tbody className="text-slate-700">
              <tr className="align-top">
                <td className="border-b border-slate-100 px-3 py-2">Verification scope</td>
                <td className="border-b border-slate-100 px-3 py-2">Max claims to verify per run</td>
                <td className="border-b border-slate-100 px-3 py-2">
                  <Input
                    type="number"
                    min={1}
                    max={5}
                    value={values.max_claims_to_verify_per_run}
                    onChange={(event) =>
                      onChange('max_claims_to_verify_per_run', Number(event.target.value))
                    }
                    disabled={disabled}
                    className={cn("h-9 rounded-lg px-3 text-sm", disabled && "bg-slate-100 cursor-not-allowed")}
                  />
                </td>
                <td className="border-b border-slate-100 px-3 py-2">
                  {ranges?.max_claims_to_verify_per_run || '1-5'}
                </td>
              </tr>
              <tr className="align-top">
                <td className="border-b border-slate-100 px-3 py-2">Verification scope</td>
                <td className="border-b border-slate-100 px-3 py-2">Max claims to extract</td>
                <td className="border-b border-slate-100 px-3 py-2">
                  <Input
                    type="number"
                    min={1}
                    max={10}
                    value={values.max_claims_to_extract}
                    onChange={(event) => onChange('max_claims_to_extract', Number(event.target.value))}
                    disabled={disabled}
                    className={cn("h-9 rounded-lg px-3 text-sm", disabled && "bg-slate-100 cursor-not-allowed")}
                  />
                </td>
                <td className="border-b border-slate-100 px-3 py-2">{ranges?.max_claims_to_extract || '1-10'}</td>
              </tr>
              <tr className="align-top">
                <td className="border-b border-slate-100 px-3 py-2">Claim selection</td>
                <td className="border-b border-slate-100 px-3 py-2">Lower-priority cutoff (worthiness)</td>
                <td className="border-b border-slate-100 px-3 py-2">
                  <Input
                    type="number"
                    min={0}
                    max={1}
                    step="0.1"
                    aria-label={`${modeLabel} lower-priority cutoff`}
                    value={values.low_priority_max}
                    onChange={(event) => onChange('low_priority_max', Number(event.target.value))}
                    disabled={disabled}
                    className={cn("h-9 rounded-lg px-3 text-sm", disabled && "bg-slate-100 cursor-not-allowed")}
                  />
                </td>
                <td className="border-b border-slate-100 px-3 py-2">
                  {ranges?.low_priority_max || '0.0-1.0'}. Claims scoring at or below it are listed as lower
                  priority and not pre-selected.
                </td>
              </tr>
              <tr className="align-top">
                <td className="border-b border-slate-100 px-3 py-2">Evidence sources</td>
                <td className="border-b border-slate-100 px-3 py-2">Max web search results (Tavily)</td>
                <td className="border-b border-slate-100 px-3 py-2">
                  <Input
                    type="number"
                    min={1}
                    max={MAX_SOURCE_RESULTS}
                    value={values.max_web_sources}
                    onChange={(event) => onChange('max_web_sources', Number(event.target.value))}
                    disabled={disabled}
                    className={cn("h-9 rounded-lg px-3 text-sm", disabled && "bg-slate-100 cursor-not-allowed")}
                  />
                </td>
                <td className="border-b border-slate-100 px-3 py-2">{ranges?.max_sources || `1-${MAX_SOURCE_RESULTS}`}</td>
              </tr>
              <tr className="align-top">
                <td className="border-b border-slate-100 px-3 py-2">Evidence sources</td>
                <td className="border-b border-slate-100 px-3 py-2">Wikipedia search</td>
                <td className="border-b border-slate-100 px-3 py-2">
                  <select
                    aria-label={`${modeLabel} Wikipedia search`}
                    value={values.wikipedia_enabled ? 'on' : 'off'}
                    onChange={(event) => onChange('wikipedia_enabled', event.target.value === 'on')}
                    disabled={disabled}
                    className={cn("h-9 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 focus-visible:ring-offset-2 focus-visible:ring-offset-white", disabled && "bg-slate-100 cursor-not-allowed")}
                  >
                    <option value="on">On</option>
                    <option value="off">Off</option>
                  </select>
                </td>
                <td className="border-b border-slate-100 px-3 py-2">
                  On | Off. Off: Wikipedia is not searched; Wikipedia pages found by the web search are still used.
                </td>
              </tr>
              <tr className="align-top">
                <td className="border-b border-slate-100 px-3 py-2">Evidence sources</td>
                <td className="border-b border-slate-100 px-3 py-2">Max Wikipedia results</td>
                <td className="border-b border-slate-100 px-3 py-2">
                  <Input
                    type="number"
                    min={1}
                    max={MAX_SOURCE_RESULTS}
                    value={values.max_wikipedia_sources}
                    onChange={(event) => onChange('max_wikipedia_sources', Number(event.target.value))}
                    disabled={disabled || !values.wikipedia_enabled}
                    className={cn("h-9 rounded-lg px-3 text-sm", (disabled || !values.wikipedia_enabled) && "bg-slate-100 cursor-not-allowed")}
                  />
                </td>
                <td className="border-b border-slate-100 px-3 py-2">{ranges?.max_sources || `1-${MAX_SOURCE_RESULTS}`}</td>
              </tr>
              <tr className="align-top">
                <td className="px-3 py-2">Evidence sources</td>
                <td className="px-3 py-2">Max Google Fact Check results</td>
                <td className="px-3 py-2">
                  <Input
                    type="number"
                    min={1}
                    max={MAX_SOURCE_RESULTS}
                    value={values.max_fact_check_sources}
                    onChange={(event) => onChange('max_fact_check_sources', Number(event.target.value))}
                    disabled={disabled}
                    className={cn("h-9 rounded-lg px-3 text-sm", disabled && "bg-slate-100 cursor-not-allowed")}
                  />
                </td>
                <td className="px-3 py-2">{ranges?.max_sources || `1-${MAX_SOURCE_RESULTS}`}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  )
}

export function ToolSettings({ settingsConfig, onSave, isAdmin = false }) {
  const [form, setForm] = useState(null)
  const [status, setStatus] = useState('idle')
  const [error, setError] = useState(null)

  useEffect(() => {
    if (!settingsConfig) return
    setForm({
      basic: {
        max_claims_to_verify_per_run: settingsConfig.basic?.max_claims_to_verify_per_run ?? 5,
        max_claims_to_extract: settingsConfig.basic?.max_claims_to_extract ?? 10,
        max_web_sources: settingsConfig.basic?.max_web_sources ?? 5,
        max_wikipedia_sources: settingsConfig.basic?.max_wikipedia_sources ?? 3,
        max_fact_check_sources: settingsConfig.basic?.max_fact_check_sources ?? 3,
        wikipedia_enabled: settingsConfig.basic?.wikipedia_enabled ?? true,
        low_priority_max: settingsConfig.basic?.low_priority_max ?? 0.5,
      },
      comprehensive: {
        max_claims_to_verify_per_run: settingsConfig.comprehensive?.max_claims_to_verify_per_run ?? 5,
        max_claims_to_extract: settingsConfig.comprehensive?.max_claims_to_extract ?? 10,
        max_web_sources: settingsConfig.comprehensive?.max_web_sources ?? 5,
        max_wikipedia_sources: settingsConfig.comprehensive?.max_wikipedia_sources ?? 3,
        max_fact_check_sources: settingsConfig.comprehensive?.max_fact_check_sources ?? 3,
        wikipedia_enabled: settingsConfig.comprehensive?.wikipedia_enabled ?? true,
        low_priority_max: settingsConfig.comprehensive?.low_priority_max ?? 0.5,
      },
      performance_cost_controls: {
        model_choice: settingsConfig.basic?.model_choice_current || 'gpt-6-luna',
        reasoning_level: settingsConfig.basic?.reasoning_level_current || 'medium',
        per_claim_timeout_seconds: settingsConfig.basic?.per_claim_timeout_seconds ?? 90,
        tavily_search_depth: settingsConfig.basic?.tavily_search_depth || 'basic',
        verdict_method: settingsConfig.basic?.verdict_method || 'model_guided',
      },
    })
    setStatus('idle')
    setError(null)
  }, [settingsConfig])

  const modelChoices = useMemo(
    () => settingsConfig?.basic?.model_choices || ['gpt-6-luna', 'gpt-6.1-terra', 'gpt-6.2-sol'],
    [settingsConfig]
  )

  const reasoningLevels = settingsConfig?.basic?.reasoning_levels || ['low', 'medium', 'high']

  if (!settingsConfig || !form) {
    return (
      <Card className="border-slate-200">
        <CardContent className="py-8 text-sm text-slate-600">Settings are not available.</CardContent>
      </Card>
    )
  }

  const reasoningEnabled = isAdmin && form.performance_cost_controls.model_choice.startsWith('gpt-6')

  const setModeField = (mode, key, value) => {
    setForm((prev) => ({
      ...prev,
      [mode]: {
        ...prev[mode],
        [key]: value,
      },
    }))
  }

  const setPerfField = (key, value) => {
    setForm((prev) => ({
      ...prev,
      performance_cost_controls: {
        ...prev.performance_cost_controls,
        [key]: value,
      },
    }))
  }

  const handleSave = async () => {
    if (!onSave) return

    // Validate claim numbers are >= 1
    if (form.basic.max_claims_to_verify_per_run < 1 || form.basic.max_claims_to_extract < 1) {
      setStatus('error')
      setError('Number of claims must be at least 1')
      return
    }
    if (form.comprehensive.max_claims_to_verify_per_run < 1 || form.comprehensive.max_claims_to_extract < 1) {
      setStatus('error')
      setError('Number of claims must be at least 1')
      return
    }
    // Validate source limits are between 1 and MAX_SOURCE_RESULTS
    const validLimit = (value) => Number.isInteger(value) && value >= 1 && value <= MAX_SOURCE_RESULTS
    const sourceKeys = ['max_web_sources', 'max_wikipedia_sources', 'max_fact_check_sources']
    if (!['basic', 'comprehensive'].every((mode) => sourceKeys.every((key) => validLimit(form[mode][key])))) {
      setStatus('error')
      setError(`Source limits must be between 1 and ${MAX_SOURCE_RESULTS}`)
      return
    }
    const validCutoff = (value) => Number.isFinite(value) && value >= 0 && value <= 1
    if (!validCutoff(form.basic.low_priority_max) || !validCutoff(form.comprehensive.low_priority_max)) {
      setStatus('error')
      setError('Lower-priority cutoff must be between 0.0 and 1.0')
      return
    }
    if (form.performance_cost_controls.per_claim_timeout_seconds < 1) {
      setStatus('error')
      setError('Timeout must be at least 1 second')
      return
    }

    setStatus('saving')
    setError(null)
    try {
      const payload = {
        basic: form.basic,
        comprehensive: form.comprehensive,
        performance_cost_controls: form.performance_cost_controls,
      }
      await onSave(payload)
      console.log('Settings saved successfully')

      // Trigger backend reload to apply settings immediately
      try {
        const reloadResult = await postReloadSettings()
        console.log('Backend settings reloaded:', reloadResult)
        setStatus('saved')
      } catch (reloadErr) {
        console.error('Failed to reload backend settings:', reloadErr)
        // Still mark as saved since the settings were written to file
        setStatus('saved')
        setError('Settings saved but backend reload failed. Restart may be needed.')
      }
    } catch (err) {
      setStatus('error')
      setError(err?.response?.data?.detail || err?.message || 'Failed to save settings')
    }
  }

  return (
    <div className="space-y-4">
      {!isAdmin && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
          🔒 Login as admin to edit these settings
        </div>
      )}
      <ModeSettingsTable
        modeLabel="Basic"
        values={form.basic}
        ranges={settingsConfig.ranges}
        onChange={(key, value) => setModeField('basic', key, value)}
        disabled={!isAdmin}
      />
      <ModeSettingsTable
        modeLabel="Comprehensive"
        values={form.comprehensive}
        ranges={settingsConfig.ranges}
        onChange={(key, value) => setModeField('comprehensive', key, value)}
        disabled={!isAdmin}
      />

      <Card className="border-slate-200">
        <CardHeader>
          <CardTitle className="text-base">Performance/cost controls</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full min-w-[760px] border-collapse text-left text-sm">
              <thead className="bg-slate-50 text-slate-900">
                <tr>
                  <th className="border-b border-slate-200 px-3 py-2 font-semibold">Setting</th>
                  <th className="border-b border-slate-200 px-3 py-2 font-semibold">Value</th>
                  <th className="border-b border-slate-200 px-3 py-2 font-semibold">Allowed range/options</th>
                </tr>
              </thead>
              <tbody className="text-slate-700">
                <tr className="align-top">
                  <td className="border-b border-slate-100 px-3 py-2">Model choice</td>
                  <td className="border-b border-slate-100 px-3 py-2">
                    <select
                      value={form.performance_cost_controls.model_choice}
                      onChange={(event) => setPerfField('model_choice', event.target.value)}
                      disabled={!isAdmin}
                      className={cn("h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 focus-visible:ring-offset-2 focus-visible:ring-offset-white", !isAdmin && "bg-slate-100 cursor-not-allowed")}
                    >
                      {modelChoices.map((m) => (
                        <option key={m} value={m}>
                          {m}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="border-b border-slate-100 px-3 py-2">{modelChoices.join(', ')}</td>
                </tr>
                <tr className="align-top">
                  <td className="border-b border-slate-100 px-3 py-2">Reasoning level</td>
                  <td className="border-b border-slate-100 px-3 py-2">
                    <select
                      aria-label="Reasoning level"
                      value={form.performance_cost_controls.reasoning_level}
                      onChange={(event) => setPerfField('reasoning_level', event.target.value)}
                      disabled={!reasoningEnabled}
                      className={cn("h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 focus-visible:ring-offset-2 focus-visible:ring-offset-white", !reasoningEnabled && "bg-slate-100 text-slate-400 cursor-not-allowed")}
                    >
                      {reasoningLevels.map((level) => (
                        <option key={level} value={level}>
                          {level}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="border-b border-slate-100 px-3 py-2">
                    {reasoningLevels.join(' | ')} (gpt-6 models)
                  </td>
                </tr>
                <tr className="align-top">
                  <td className="border-b border-slate-100 px-3 py-2">Tavily search depth</td>
                  <td className="border-b border-slate-100 px-3 py-2">
                    <select
                      value={form.performance_cost_controls.tavily_search_depth}
                      onChange={(event) => setPerfField('tavily_search_depth', event.target.value)}
                      disabled={!isAdmin}
                      className={cn("h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 focus-visible:ring-offset-2 focus-visible:ring-offset-white", !isAdmin && "bg-slate-100 cursor-not-allowed")}
                    >
                      <option value="basic">Basic (faster, cheaper)</option>
                      <option value="advanced">Advanced (more thorough, slower)</option>
                    </select>
                  </td>
                  <td className="border-b border-slate-100 px-3 py-2">basic | advanced</td>
                </tr>
                <tr className="align-top">
                  <td className="border-b border-slate-100 px-3 py-2">Verdict method</td>
                  <td className="border-b border-slate-100 px-3 py-2">
                    <select
                      aria-label="Verdict method"
                      value={form.performance_cost_controls.verdict_method}
                      onChange={(event) => setPerfField('verdict_method', event.target.value)}
                      disabled={!isAdmin}
                      className={cn("h-10 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 focus-visible:ring-offset-2 focus-visible:ring-offset-white", !isAdmin && "bg-slate-100 cursor-not-allowed")}
                    >
                      <option value="model_guided">AI, evidence-guided (default)</option>
                      <option value="model_checked">Legacy: AI, credibility threshold</option>
                      <option value="rule">Legacy: rule only</option>
                    </select>
                  </td>
                  <td
                    className="border-b border-slate-100 px-3 py-2"
                    title="Evidence-guided: the AI judges evidence quality and sufficiency; scores are guidance. Source IDs, quotations and consistency are checked. Validation failure cannot trigger a source-count verdict. Legacy methods reproduce earlier behavior."
                  >
                    Evidence-guided | Credibility threshold | Rule only
                  </td>
                </tr>
                <tr className="align-top">
                  <td className="px-3 py-2">Per-claim timeout (seconds)</td>
                  <td className="px-3 py-2">
                    <Input
                      type="number"
                      min={1}
                      step="1"
                      value={form.performance_cost_controls.per_claim_timeout_seconds}
                      onChange={(event) =>
                        setPerfField('per_claim_timeout_seconds', Number(event.target.value))
                      }
                      disabled={!isAdmin}
                      className={cn("h-9 rounded-lg px-3 text-sm", !isAdmin && "bg-slate-100 cursor-not-allowed")}
                    />
                  </td>
                  <td className="px-3 py-2">Positive number (seconds)</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div className="mt-4 flex items-center justify-end gap-3">
            <Button onClick={handleSave} disabled={status === 'saving' || !isAdmin}>
              {status === 'saving' ? 'Saving...' : 'Save'}
            </Button>
          </div>
          {status === 'saved' && !error && (
            <p className="mt-2 text-sm text-emerald-700">Settings saved and applied successfully.</p>
          )}
          {status === 'error' && <p className="mt-2 text-sm text-rose-700">{error}</p>}
        </CardContent>
      </Card>
    </div>
  )
}
