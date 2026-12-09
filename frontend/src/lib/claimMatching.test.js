import { test } from 'node:test'
import assert from 'node:assert/strict'
import { comparisonStats, matchClaims } from './claimMatching.js'

const studies = 'Experimental studies have investigated the effects of AI-assisted learning on academic performance.'
const twenty = 'Students who regularly use generative AI achieve at least 20% higher academic results than students who do not use AI.'
const depends = 'The effectiveness of AI-assisted learning may depend on how students interact with AI and how learning activities are designed.'
const employ = 'Educational institutions that restrict generative AI use will produce graduates with lower employability.'

test('pairs claims by their wording, not their position', () => {
  const result = matchClaims([studies, twenty, depends, employ], [twenty, depends])
  assert.deepEqual(result.pairs.map(({ student, ai }) => [student, ai]), [[1, 0], [2, 1]])
  assert.deepEqual(result.unmatchedStudent, [0, 3])
  assert.deepEqual(result.unmatchedAi, [])
})

test('a reworded claim still pairs with the same claim', () => {
  const result = matchClaims(
    ['Regular users of generative AI get academic results at least 20% higher than non-users.'],
    [depends, twenty]
  )
  assert.deepEqual(result.pairs.map(({ student, ai }) => [student, ai]), [[0, 1]])
})

test('each claim is paired at most once', () => {
  const fp = 'Research has demonstrated that automated AI-content detectors can produce false-positive results.'
  const fn = 'Research has demonstrated that automated AI-content detectors can produce false-negative results.'
  const result = matchClaims([fp, fn], [fn, fp])
  assert.deepEqual(result.pairs.map(({ student, ai }) => [student, ai]), [[0, 1], [1, 0]])
})

test('unrelated claims are not paired', () => {
  const result = matchClaims(['The Eiffel Tower was completed in 1889.'], [twenty])
  assert.deepEqual(result.pairs, [])
  assert.deepEqual(result.unmatchedStudent, [0])
  assert.deepEqual(result.unmatchedAi, [0])
})

test('statistics cover compared pairs only', () => {
  const student = [
    { claim: studies, verdict: 'SUPPORTED', confidence: 0.9 },
    { claim: twenty, verdict: 'REFUTED', confidence: 0.75 },
    { claim: depends, verdict: 'SUPPORTED', confidence: 0.85 },
  ]
  const ai = [
    { claim: twenty, verdict: 'REFUTED', confidence: 0.72 },
    { claim: depends, verdict: 'INSUFFICIENT_INFORMATION', confidence: 0.65 },
  ]
  const { pairs } = matchClaims(student.map((c) => c.claim), ai.map((c) => c.claim))
  const stats = comparisonStats(pairs, student, ai)
  assert.equal(stats.compared, 2)
  assert.equal(stats.agreements, 1)
  assert.equal(stats.agreementRate, 50)
  assert.ok(Math.abs(stats.avgConfidenceDiff - 0.115) < 1e-9)
})

test('no compared pairs gives no rate', () => {
  assert.deepEqual(comparisonStats([], [], []), { compared: 0, agreements: 0, agreementRate: null, avgConfidenceDiff: null })
})
