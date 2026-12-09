import { Card, CardContent, CardHeader, CardTitle } from '../ui/card'

const EXAMPLE_COUNT = 6

// Score bands match the verdict rules: 0.70 is the credibility line.
function scoreStyle(score) {
  if (score >= 0.8) return 'bg-emerald-50 border-emerald-200 text-emerald-900'
  if (score >= 0.7) return 'bg-sky-50 border-sky-200 text-sky-900'
  if (score > 0.6) return 'bg-amber-50 border-amber-200 text-amber-900'
  return 'bg-slate-50 border-slate-200 text-slate-900'
}

// Example addresses for a category: site sections, then the first two address
// patterns (e.g. "any .gov site", the most telling example), then named sites.
function examplesOf(category) {
  const patterns = (category.tld_patterns || []).map((t) => `any ${t} site`)
  return [
    ...(category.url_prefixes || []),
    ...patterns.slice(0, 2),
    ...(category.domain_whitelist || []),
    ...(category.subdomain_suffixes || []).map((s) => `*${s}`),
    ...patterns.slice(2),
  ]
}

function exclusionsOf(category) {
  return [
    ...(category.exclude_path_prefixes || []).map((p) => (p.endsWith('~') ? `${p}name pages` : `${p} pages`)),
    ...(category.exclude_subdomains || []).map((s) => `${s}. subdomains`),
  ]
}

function CategoryCard({ category }) {
  const examples = examplesOf(category)
  const exclusions = exclusionsOf(category)
  const shown = examples.slice(0, EXAMPLE_COUNT)
  const more = examples.length - shown.length
  return (
    <div className={`rounded-2xl border px-4 py-3 ${scoreStyle(category.score)}`}>
      <div className="flex items-start justify-between gap-3">
        <p className="font-semibold">{category.description}</p>
        <span className="shrink-0 rounded-full bg-white/80 px-2 py-0.5 text-xs font-semibold">
          {category.score.toFixed(2)}
        </span>
      </div>
      {category.justification && <p className="mt-1 text-xs leading-relaxed">{category.justification}</p>}
      {category.limitations && (
        <p className="mt-1 text-xs leading-relaxed opacity-80">
          <span className="font-semibold">Limitations:</span> {category.limitations}
        </p>
      )}
      <p className="mt-2 text-xs leading-relaxed">
        <span className="font-semibold">Examples:</span>{' '}
        {shown.length ? shown.join(', ') : 'any site not matched by another category'}
        {more > 0 && ` and ${more} more`}
      </p>
      {exclusions.length > 0 && (
        <p className="mt-1 text-xs leading-relaxed">
          <span className="font-semibold">Not covered (scored as general web):</span> {exclusions.join(', ')}
        </p>
      )}
    </div>
  )
}

export function DomainLegend({ categories }) {
  if (!categories) return null
  const entries = Object.entries(categories)
    .filter(([, category]) => typeof category.score === 'number')
    .sort(([, a], [, b]) => b.score - a.score)
  return (
    <Card className="border-slate-200">
      <CardHeader>
        <CardTitle className="text-base">Domain Categories</CardTitle>
        <p className="text-xs text-slate-600">
          Wikipedia pages (0.80) and fact-check API results (0.95) have fixed scores and are not listed here.
          Sources scoring 0.70 or more count as credible.
        </p>
      </CardHeader>
      <CardContent className="grid grid-cols-1 gap-3 text-sm md:grid-cols-2">
        {entries.map(([key, category]) => (
          <CategoryCard key={key} category={category} />
        ))}
      </CardContent>
    </Card>
  )
}
