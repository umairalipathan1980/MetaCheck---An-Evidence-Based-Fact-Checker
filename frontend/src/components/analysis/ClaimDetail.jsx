import { useState } from 'react'
import { Badge } from '../ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '../ui/card'
import { verdictColors, verdictLabel, stanceColors } from '../../lib/types'
import { cn } from '../../lib/utils'

// Excerpts longer than this start collapsed to three lines
const SNIPPET_COLLAPSE_CHARS = 300

function Snippet({ text }) {
  const [expanded, setExpanded] = useState(false)
  if (!text) return null
  const long = text.length > SNIPPET_COLLAPSE_CHARS
  return (
    <div className="mt-2">
      <p className="text-xs uppercase text-slate-500">Snippet</p>
      <p className={cn('text-sm text-slate-700', long && !expanded && 'line-clamp-3')}>{text}</p>
      {long ? (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          className="mt-1 text-xs font-semibold text-emerald-700 hover:underline"
        >
          {expanded ? 'Show less' : 'Show full excerpt'}
        </button>
      ) : null}
    </div>
  )
}

function KeySources({ sources }) {
  if (!sources?.length) return null

  const renderSource = (src) => {
    try {
      const match = src.match(/\[(https?:\/\/[^\]]+)\]/)
      if (match) {
        const url = match[1]
        const label = src.replace(match[0], '').trim() || url
        return (
          <a href={url} target="_blank" rel="noreferrer" className="text-emerald-700 hover:underline break-all">
            {label}
          </a>
        )
      }
    } catch (e) {
      return src
    }
    return src
  }

  return (
    <div className="space-y-2">
      <h4 className="text-sm font-semibold text-slate-800">Key Sources</h4>
      <ul className="list-disc space-y-1 pl-4 text-sm text-slate-700">
        {sources.map((src, idx) => (
          <li key={idx} className="break-words">
            {renderSource(src)}
          </li>
        ))}
      </ul>
    </div>
  )
}

// Colour of the AI's evidence-quality rating
const qualityColors = {
  strong: 'bg-emerald-50 text-emerald-700',
  limited: 'bg-sky-50 text-sky-700',
  unknown: 'bg-amber-50 text-amber-800',
  unreliable: 'bg-rose-50 text-rose-700',
}

function EvidenceList({ evidence, sourcesAssessed, sourceQuality = {}, mode = 'basic' }) {
  if (!evidence?.length) return <p className="text-sm text-slate-600">No evidence listed.</p>

  const isComprehensive = mode === 'comprehensive'

  const detailByUrl = {}
  if (sourcesAssessed?.length) {
    sourcesAssessed.forEach((s) => {
      if (s.url) {
        detailByUrl[s.url] = s
      }
    })
  }

  if (!isComprehensive) {
    return (
      <div className="space-y-3">
        {evidence.map((ev, idx) => (
          <div
            key={idx}
            className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-800 shadow-sm"
          >
            <div className="flex flex-wrap items-center gap-2">
              <Badge
                className={cn('border', stanceColors[ev.stance] || 'bg-slate-100 text-slate-700 border-slate-200')}
              >
                {ev.source_type} | {ev.stance || 'n/a'}
              </Badge>
              <span className="rounded-lg bg-white px-2 py-1 text-xs text-slate-600">
                Cred: {(ev.credibility_score ?? 0).toFixed(2)}
              </span>
              <span className="rounded-lg bg-white px-2 py-1 text-xs text-slate-600">
                Relevance: {(ev.relevance_score ?? 0).toFixed(2)}
              </span>
              {sourceQuality[ev.source_id] ? (
                <span
                  className={cn(
                    'rounded-lg px-2 py-1 text-xs font-semibold',
                    qualityColors[sourceQuality[ev.source_id].evidence_quality] || 'bg-white text-slate-600'
                  )}
                >
                  Quality: {sourceQuality[ev.source_id].evidence_quality}
                </span>
              ) : null}
            </div>

            <div className="mt-2">
              <p className="font-semibold text-slate-900">{ev.source_name}</p>
              {ev.url ? (
                <a
                  href={ev.url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-xs text-emerald-700 hover:underline break-all"
                >
                  {ev.url}
                </a>
              ) : null}
            </div>

            {sourceQuality[ev.source_id]?.reasoning ? (
              <p className="mt-2 text-xs text-slate-600">
                <span className="font-semibold uppercase text-slate-500">Evidence quality: </span>
                {sourceQuality[ev.source_id].reasoning}
              </p>
            ) : null}

            <Snippet key={`${ev.url}-${ev.snippet?.length}`} text={ev.snippet} />
          </div>
        ))}
      </div>
    )
  }

  return (
    <div className="space-y-3">
      {evidence.map((ev, idx) => {
        const detail = detailByUrl[ev.url] || {}
        const title = detail.title || ev.source_name
        const credibilityText = detail.credibility_reasoning || ''
        const relevanceText = detail.relevance_reasoning || ''
        const stanceText = detail.stance_reasoning || ''
        const keyQuotes = detail.key_quotes || []
        const credibilityFactors = detail.credibility_factors || []
        const relevanceFactors = detail.relevance_factors || []

        return (
          <div
            key={idx}
            className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-800 shadow-sm"
          >
            <div className="flex flex-wrap items-center gap-2">
              <Badge
                className={cn('border', stanceColors[ev.stance] || 'bg-slate-100 text-slate-700 border-slate-200')}
              >
                {ev.source_type} | {ev.stance || 'n/a'}
              </Badge>
              <span className="rounded-lg bg-white px-2 py-1 text-xs text-slate-600">
                Cred: {(ev.credibility_score ?? 0).toFixed(2)}
              </span>
              <span className="rounded-lg bg-white px-2 py-1 text-xs text-slate-600">
                Relevance: {(ev.relevance_score ?? 0).toFixed(2)}
              </span>
            </div>

            <div className="mt-2">
              <p className="font-semibold text-slate-900">{title}</p>
              {ev.url ? (
                <a
                  href={ev.url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-xs text-emerald-700 hover:underline break-all"
                >
                  {ev.url}
                </a>
              ) : null}
            </div>

            {credibilityText && (
              <div className="mt-2">
                <p className="text-xs uppercase text-slate-500">Credibility</p>
                <p className="text-sm text-slate-700">{credibilityText}</p>
                {credibilityFactors.length ? (
                  <p className="text-xs text-slate-500">Factors: {credibilityFactors.join(', ')}</p>
                ) : null}
              </div>
            )}

            {relevanceText && (
              <div className="mt-2">
                <p className="text-xs uppercase text-slate-500">Relevance</p>
                <p className="text-sm text-slate-700">{relevanceText}</p>
                {relevanceFactors.length ? (
                  <p className="text-xs text-slate-500">Factors: {relevanceFactors.join(', ')}</p>
                ) : null}
              </div>
            )}

            {stanceText && (
              <div className="mt-2">
                <p className="text-xs uppercase text-slate-500">Stance reasoning</p>
                <p className="text-sm text-slate-700">{stanceText}</p>
              </div>
            )}

            {detail.evidence_quality_reasoning && (
              <div className="mt-2">
                <p className="text-xs uppercase text-slate-500">Evidence quality: {detail.evidence_quality}</p>
                <p className="text-sm text-slate-700">{detail.evidence_quality_reasoning}</p>
              </div>
            )}

            {keyQuotes.length ? (
              <div className="mt-2 space-y-1">
                <p className="text-xs uppercase text-slate-500">Key Evidence</p>
                {keyQuotes.map((quote, qIdx) => (
                  <p key={qIdx} className="rounded-xl bg-white px-3 py-2 text-sm text-slate-800">
                    {quote}
                  </p>
                ))}
              </div>
            ) : null}

            <Snippet key={`${ev.url}-${ev.snippet?.length}`} text={ev.snippet} />
          </div>
        )
      })}
    </div>
  )
}

function VerdictReasoning({ reasoning, method }) {
  if (!reasoning) return null
  return (
    <div className="space-y-2">
      <div className="grid grid-cols-1 gap-2 text-sm text-slate-700 md:grid-cols-3">
        <div className="rounded-xl bg-emerald-50 p-3">
          <p className="text-xs uppercase text-emerald-700">Supporting weight</p>
          <p className="text-lg font-semibold text-emerald-900">{reasoning.supporting_weight?.toFixed(2)}</p>
        </div>
        <div className="rounded-xl bg-rose-50 p-3">
          <p className="text-xs uppercase text-rose-700">Refuting weight</p>
          <p className="text-lg font-semibold text-rose-900">{reasoning.refuting_weight?.toFixed(2)}</p>
        </div>
        <div className="rounded-xl bg-slate-50 p-3">
          <p className="text-xs uppercase text-slate-600">Neutral weight</p>
          <p className="text-lg font-semibold text-slate-900">{reasoning.neutral_weight?.toFixed(2)}</p>
        </div>
      </div>
      <p className="text-xs text-slate-500">
        {method === 'model_guided'
          ? 'Weights summarize applicable source reputation scores; they do not decide the verdict. The AI judges evidence quality and sufficiency. Copies count once.'
          : 'Supporting and refuting weights add up credible sources (0.70+) that address this claim; copies of the same text or page count once. Neutral weight is shown for information only.'}
      </p>
      <div className="rounded-xl border border-slate-200 bg-white p-3 text-sm text-slate-700">
        <p className="font-semibold text-slate-900">Decision rule</p>
        <p>{reasoning.decision_rule_applied}</p>
        {reasoning.decisive_factor && (
          <>
            <p className="mt-2 font-semibold text-slate-900">Decisive factor</p>
            <p>{reasoning.decisive_factor}</p>
          </>
        )}
        {reasoning.decisive_sources?.length ? (
          <>
            <p className="mt-2 font-semibold text-slate-900">Decisive sources</p>
            <ul className="list-disc pl-4">
              {reasoning.decisive_sources.map((src, idx) => (
                <li key={idx}>{src}</li>
              ))}
            </ul>
          </>
        ) : null}
        {reasoning.alternative_verdicts_considered?.length ? (
          <>
            <p className="mt-2 font-semibold text-slate-900">Alternatives considered</p>
            <ul className="list-disc pl-4">
              {reasoning.alternative_verdicts_considered.map((alt, idx) => (
                <li key={idx}>{alt}</li>
              ))}
            </ul>
          </>
        ) : null}
        {reasoning.why_not_alternatives ? (
          <>
            <p className="mt-2 font-semibold text-slate-900">Why alternatives were rejected</p>
            <p>{reasoning.why_not_alternatives}</p>
          </>
        ) : null}
        {reasoning.confidence_reasoning ? (
          <>
            <p className="mt-2 font-semibold text-slate-900">Confidence reasoning</p>
            <p>{reasoning.confidence_reasoning}</p>
          </>
        ) : null}
        {reasoning.confidence_factors?.length ? (
          <>
            <p className="mt-2 font-semibold text-slate-900">Confidence factors</p>
            <ul className="list-disc pl-4">
              {reasoning.confidence_factors.map((f, idx) => (
                <li key={idx}>{f}</li>
              ))}
            </ul>
          </>
        ) : null}
      </div>
    </div>
  )
}

function SearchQueries({ queries }) {
  if (!queries?.length) return null
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-semibold text-slate-800">Search Strategy</h4>
      <div className="grid gap-2 md:grid-cols-2">
        {queries.map((q, idx) => (
          <div key={idx} className="rounded-2xl border border-slate-200 bg-white p-3 text-sm">
            <p className="font-semibold text-slate-900">{q.query_text}</p>
            <p className="text-xs text-slate-500">Tool: {q.source_tool} | Strategy: {q.search_strategy}</p>
            <p className="mt-1 text-slate-700">{q.query_reasoning}</p>
          </div>
        ))}
      </div>
    </div>
  )
}

function ContradictionSection({ data }) {
  if (!data) return null
  if (!data.detected) {
    return (
      <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-emerald-700">
        No contradictions detected among sources.
      </div>
    )
  }
  return (
    <div className="rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
      <p className="font-semibold">Contradictions detected ({data.severity})</p>
      {data.description ? <p className="mt-1">{data.description}</p> : null}
      {data.contradicting_sources?.length ? (
        <ul className="mt-1 list-disc pl-4">
          {data.contradicting_sources.map((src, idx) => (
            <li key={idx}>{src}</li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}

// Model-led methods expose provenance/consistency checks, not a truth guarantee.
// "accepted", or the key of the check the AI's proposal failed.
function VerdictMethodChip({ check, method, notes = [] }) {
  if (!check) return null
  const accepted = check === 'accepted'
  const label = accepted && notes.length
    ? `Verdict: AI, confidence lowered (${notes.length} ${notes.length === 1 ? 'note' : 'notes'})`
    : accepted
    ? 'Verdict: AI, citation checks passed'
    : method === 'model_guided'
      ? 'Verdict: assessment could not be validated'
      : check === 'no_proposal'
      ? 'Verdict: rule (AI proposed none)'
      : 'Verdict: rule (AI proposal failed a check)'
  return (
    <span
      className={cn(
        'rounded-xl px-3 py-1 text-xs font-semibold',
        accepted && !notes.length ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'
      )}
      title={notes.join(' ') || undefined}
    >
      {label}
    </span>
  )
}

export function ClaimDetail({ claimResult, mode = 'basic' }) {
  if (!claimResult) return null
  const { claim, verdict, confidence, justification, key_sources, evidence_list, metacognitive_detail, verdict_check } = claimResult
  const isComprehensive = mode === 'comprehensive'

  return (
    <Card className="border-slate-200 bg-white shadow-[0_20px_60px_rgba(15,23,42,0.10)]">
      <CardHeader className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <Badge className={cn('border', verdictColors[verdict] || 'bg-slate-100 text-slate-700 border-slate-200')}>
            {verdictLabel(verdict)}
          </Badge>
          <span className="rounded-xl bg-slate-50 px-3 py-1 text-sm text-slate-700">
            Confidence (estimate) {(confidence ?? 0).toFixed(2)}
          </span>
          <span className="rounded-xl bg-slate-50 px-3 py-1 text-xs font-semibold uppercase text-slate-600">
            Mode: {mode}
          </span>
          <VerdictMethodChip
            check={verdict_check}
            method={claimResult.verdict_method}
            notes={claimResult.verdict_notes || []}
          />
        </div>
        <CardTitle className="text-xl leading-tight">{claim}</CardTitle>
        <p className="text-sm text-slate-600">{justification}</p>
      </CardHeader>
      <CardContent className="space-y-6">
        {!isComprehensive && (
          <div className="rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-700">
            Basic mode shows essential facts only. Re-run in comprehensive mode to see full metacognitive reasoning.
          </div>
        )}
        <KeySources sources={key_sources} />
        <EvidenceList
          evidence={evidence_list}
          sourcesAssessed={metacognitive_detail?.sources_assessed}
          sourceQuality={claimResult.source_quality || {}}
          mode={mode}
        />
        {isComprehensive && metacognitive_detail?.contradiction_detection ? (
          <div className="space-y-2">
            <h4 className="text-sm font-semibold text-slate-800">Contradiction analysis</h4>
            <ContradictionSection data={metacognitive_detail.contradiction_detection} />
          </div>
        ) : null}
        {isComprehensive && metacognitive_detail?.verdict_reasoning && (
          <VerdictReasoning reasoning={metacognitive_detail.verdict_reasoning} method={claimResult.verdict_method} />
        )}
        {isComprehensive && metacognitive_detail?.search_queries && (
          <SearchQueries queries={metacognitive_detail.search_queries} />
        )}
        {isComprehensive && metacognitive_detail?.ai_uncertainties?.length ? (
          <div>
            <h4 className="text-sm font-semibold text-slate-800">AI Uncertainties</h4>
            <ul className="list-disc pl-4 text-sm text-slate-700">
              {metacognitive_detail.ai_uncertainties.map((item, idx) => (
                <li key={idx}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {isComprehensive && metacognitive_detail?.assumptions_made?.length ? (
          <div>
            <h4 className="text-sm font-semibold text-slate-800">Assumptions</h4>
            <ul className="list-disc pl-4 text-sm text-slate-700">
              {metacognitive_detail.assumptions_made.map((item, idx) => (
                <li key={idx}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {isComprehensive && metacognitive_detail?.potential_weaknesses?.length ? (
          <div>
            <h4 className="text-sm font-semibold text-slate-800">Potential weaknesses</h4>
            <ul className="list-disc pl-4 text-sm text-slate-700">
              {metacognitive_detail.potential_weaknesses.map((item, idx) => (
                <li key={idx}>{item}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {isComprehensive && metacognitive_detail?.metacognitive_summary ? (
          <div>
            <h4 className="text-sm font-semibold text-slate-800">Metacognitive summary</h4>
            <p className="text-sm text-slate-700">{metacognitive_detail.metacognitive_summary}</p>
          </div>
        ) : null}
        {isComprehensive && metacognitive_detail?.total_assessment_time ? (
          <p className="text-xs text-slate-500">
            Total assessment time: {metacognitive_detail.total_assessment_time.toFixed(1)} seconds
          </p>
        ) : null}
      </CardContent>
    </Card>
  )
}
