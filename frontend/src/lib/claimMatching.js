// Pairs the student's claims with the AI-verified claims by wording, so a
// comparison never depends on the order in which either list was made.

const STOPWORDS = new Set(
  'a an and are as at be been by can could did do does for from had has have how if in into is it its may might more most of on or so than that the their there these they this those to was were what when which who will with would'.split(' ')
)

// A claim pairs when the shared words cover at least this share of the
// shorter claim's words, and at least MIN_SHARED words are shared.
const MIN_COVERAGE = 0.5
const MIN_SHARED = 3

function contentWords(text) {
  const words = (text || '').toLowerCase().match(/[\p{L}\p{N}]+/gu) || []
  return new Set(
    words
      .filter((w) => !STOPWORDS.has(w))
      .map((w) => (w.length > 3 && w.endsWith('s') && !w.endsWith('ss') ? w.slice(0, -1) : w))
  )
}

function similarity(a, b) {
  let shared = 0
  for (const w of a) if (b.has(w)) shared++
  const smaller = Math.min(a.size, b.size)
  return { shared, coverage: smaller ? shared / smaller : 0, union: a.size + b.size - shared }
}

/**
 * Pairs claims one to one, best match first.
 * @param {string[]} studentTexts
 * @param {string[]} aiTexts
 * @returns {{pairs: {student: number, ai: number}[], unmatchedStudent: number[], unmatchedAi: number[]}}
 *   0-based indices; pairs sorted by the student's order.
 */
export function matchClaims(studentTexts, aiTexts) {
  const studentWords = studentTexts.map(contentWords)
  const aiWords = aiTexts.map(contentWords)
  const candidates = []
  studentWords.forEach((s, si) => {
    aiWords.forEach((a, ai) => {
      const { shared, coverage, union } = similarity(s, a)
      if (shared >= MIN_SHARED && coverage >= MIN_COVERAGE) {
        candidates.push({ student: si, ai, coverage, jaccard: union ? shared / union : 0 })
      }
    })
  })
  candidates.sort((x, y) => y.coverage - x.coverage || y.jaccard - x.jaccard || x.student - y.student || x.ai - y.ai)

  const usedStudent = new Set()
  const usedAi = new Set()
  const pairs = []
  for (const c of candidates) {
    if (usedStudent.has(c.student) || usedAi.has(c.ai)) continue
    usedStudent.add(c.student)
    usedAi.add(c.ai)
    pairs.push({ student: c.student, ai: c.ai })
  }
  pairs.sort((x, y) => x.student - y.student)
  return {
    pairs,
    unmatchedStudent: studentTexts.map((_, i) => i).filter((i) => !usedStudent.has(i)),
    unmatchedAi: aiTexts.map((_, i) => i).filter((i) => !usedAi.has(i)),
  }
}

/** Verdict agreement and confidence difference over the compared pairs only. */
export function comparisonStats(pairs, studentClaims, aiClaims) {
  if (!pairs.length) return { compared: 0, agreements: 0, agreementRate: null, avgConfidenceDiff: null }
  let agreements = 0
  let diff = 0
  for (const { student, ai } of pairs) {
    if (studentClaims[student]?.verdict === aiClaims[ai]?.verdict) agreements++
    diff += Math.abs((studentClaims[student]?.confidence || 0) - (aiClaims[ai]?.confidence || 0))
  }
  return {
    compared: pairs.length,
    agreements,
    agreementRate: (agreements / pairs.length) * 100,
    avgConfidenceDiff: diff / pairs.length,
  }
}
