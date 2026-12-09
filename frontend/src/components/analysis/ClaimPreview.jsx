import { useState, useEffect } from 'react'
import { ChevronDown, ChevronLeft, ChevronRight, ChevronUp } from 'lucide-react'

export function ClaimPreview({ extractedData, onVerifySelected, mode, disabled = false }) {
  const [selectedIndices, setSelectedIndices] = useState([])
  const [currentPage, setCurrentPage] = useState(0)
  const [showLowPriority, setShowLowPriority] = useState(false)
  const [showSkipped, setShowSkipped] = useState(false)

  // Extracted claims first, then the sentences no claim came from (forecasts, opinions, ...).
  // Those can be ticked and verified as written, but are never pre-selected.
  const extracted = extractedData?.claims || []
  const skipped = (extractedData?.skipped || []).map((item) => ({ text: item.text, skipped: true }))
  const claims = [...extracted, ...skipped]
  const maxVerifiable = extractedData?.max_verifiable || 10
  const CLAIMS_PER_PAGE = 5

  // Claims scoring at or below this are listed separately and not pre-selected.
  const lowPriorityMax = extractedData?.low_priority_max ?? 0.5
  const isLowPriority = (index) => (claims[index]?.worthiness_score ?? 0) <= lowPriorityMax
  const allIndices = extracted.map((_, index) => index)
  const mainIndices = allIndices.filter((index) => !isLowPriority(index))
  const lowIndices = allIndices.filter(isLowPriority)
  const skippedIndices = skipped.map((_, index) => extracted.length + index)

  // Pagination applies to the main list
  const totalPages = Math.ceil(mainIndices.length / CLAIMS_PER_PAGE)
  const startIndex = currentPage * CLAIMS_PER_PAGE
  const currentPageIndices = mainIndices.slice(startIndex, startIndex + CLAIMS_PER_PAGE)

  // The highest-priority claims (worthiness score), shown in text order; equal
  // scores keep text order. Same rule as the backend's priority_selection.
  const prioritySelection = (indices) =>
    [...indices]
      .sort((a, b) => (claims[b].worthiness_score ?? 0) - (claims[a].worthiness_score ?? 0) || a - b)
      .slice(0, maxVerifiable)
      .sort((a, b) => a - b)

  // On load, pre-select only claims above the low-priority threshold. If there
  // are none, open the lower-priority list so the user can choose.
  useEffect(() => {
    if (claims.length > 0 && selectedIndices.length === 0) {
      setSelectedIndices(prioritySelection(mainIndices))
      setShowLowPriority(mainIndices.length === 0)
      setShowSkipped(extracted.length === 0)
    }
  }, [claims.length, maxVerifiable])

  // Reset to first page when claims change
  useEffect(() => {
    setCurrentPage(0)
  }, [claims.length])

  const toggleClaim = (index) => {
    setSelectedIndices((prev) => {
      if (prev.includes(index)) {
        return prev.filter((i) => i !== index)
      } else {
        if (prev.length >= maxVerifiable) {
          return prev // Don't allow selection beyond max
        }
        return [...prev, index].sort((a, b) => a - b)
      }
    })
  }

  // Fill up to the limit by priority, including lower-priority claims if needed
  const selectAll = () => {
    const selection = prioritySelection(allIndices)
    setSelectedIndices(selection)
    if (selection.some(isLowPriority)) setShowLowPriority(true)
  }

  const deselectAll = () => {
    setSelectedIndices([])
  }

  const handleVerify = () => {
    if (selectedIndices.length > 0) {
      const selectedClaimTexts = selectedIndices
        .map((index) => claims[index]?.text)
        .filter(Boolean)
      onVerifySelected(selectedIndices, selectedClaimTexts)
    }
  }

  if (!extractedData || claims.length === 0) {
    return null
  }

  const renderClaim = (index) => {
    const claim = claims[index]
    const isSelected = selectedIndices.includes(index)
    const isDisabled = !isSelected && selectedIndices.length >= maxVerifiable

    return (
      <div
        key={index}
        className={`p-4 rounded border-2 transition-all ${
          isSelected
            ? 'border-blue-500 bg-blue-50'
            : isDisabled
            ? 'border-gray-200 bg-gray-50 opacity-50'
            : 'border-gray-200 bg-white hover:border-blue-300'
        }`}
      >
        <div className="flex items-start gap-3">
          <input
            type="checkbox"
            checked={isSelected}
            onChange={() => toggleClaim(index)}
            disabled={disabled || isDisabled}
            className="mt-1 w-5 h-5 text-blue-600 rounded focus:ring-2 focus:ring-blue-500"
          />
          <div className="flex-1">
            <div className="flex items-start justify-between gap-2">
              <p className="text-gray-800 font-medium">{claim.text}</p>
              {!claim.skipped && (
                <span
                  className={`px-2 py-1 text-xs rounded-full whitespace-nowrap ${
                    claim.worthiness_score >= 0.8
                      ? 'bg-green-100 text-green-800'
                      : claim.worthiness_score >= 0.6
                      ? 'bg-yellow-100 text-yellow-800'
                      : 'bg-gray-100 text-gray-800'
                  }`}
                >
                  Worthiness: {(claim.worthiness_score * 100).toFixed(0)}%
                </span>
              )}
            </div>
            <p className="text-xs text-gray-500 mt-1">
              {claim.skipped ? 'Sentence from the text, verified as written' : `Claim #${index + 1}`}
            </p>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="bg-white rounded-lg shadow-md p-6 mb-6">
      <div className="flex items-center justify-between mb-4">
        <div>
          <h2 className="text-2xl font-bold text-gray-800">Select Claims to Verify</h2>
          <p className="text-sm text-gray-600 mt-1">
            {extractedData.total_extracted} claim{extractedData.total_extracted !== 1 ? 's' : ''} extracted •{' '}
            {selectedIndices.length} selected •{' '}
            Max {maxVerifiable} in {mode} mode
            {totalPages > 1 && ` • Page ${currentPage + 1} of ${totalPages}`}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={selectAll}
            disabled={disabled || claims.length === 0}
            className="px-3 py-1 text-sm bg-blue-100 text-blue-700 rounded hover:bg-blue-200 disabled:opacity-50"
          >
            Select All
          </button>
          <button
            onClick={deselectAll}
            disabled={disabled || selectedIndices.length === 0}
            className="px-3 py-1 text-sm bg-gray-100 text-gray-700 rounded hover:bg-gray-200 disabled:opacity-50"
          >
            Deselect All
          </button>
        </div>
      </div>

      <div className="space-y-3 mb-4">
        {extracted.length === 0 ? (
          <p className="text-sm text-gray-600">
            No checkable factual claims were found. You can still tick sentences below to verify them as written.
          </p>
        ) : mainIndices.length === 0 ? (
          <p className="text-sm text-gray-600">
            All extracted claims have a lower verification priority. Choose the ones you want to verify below.
          </p>
        ) : (
          currentPageIndices.map(renderClaim)
        )}
      </div>

      {lowIndices.length > 0 && (
        <div className="mb-4 border border-gray-200 rounded">
          <button
            type="button"
            onClick={() => setShowLowPriority((prev) => !prev)}
            aria-expanded={showLowPriority}
            className="w-full flex items-center justify-between px-4 py-3 text-left hover:bg-gray-50"
          >
            <span className="text-sm font-medium text-gray-700">
              Lower-priority claims ({lowIndices.length})
            </span>
            {showLowPriority ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
          </button>
          {showLowPriority && (
            <div className="px-4 pb-4 space-y-3">
              <p className="text-xs text-gray-500">
                Worthiness {Math.round(lowPriorityMax * 100)}% or below, often well-known facts. They are not
                pre-selected; tick any you want verified.
              </p>
              {lowIndices.map(renderClaim)}
            </div>
          )}
        </div>
      )}

      {skippedIndices.length > 0 && (
        <div className="mb-4 border border-gray-200 rounded">
          <button
            type="button"
            onClick={() => setShowSkipped((prev) => !prev)}
            aria-expanded={showSkipped}
            className="w-full flex items-center justify-between px-4 py-3 text-left hover:bg-gray-50"
          >
            <span className="text-sm font-medium text-gray-700">
              Not extracted as claims ({skippedIndices.length})
            </span>
            {showSkipped ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
          </button>
          {showSkipped && (
            <div className="px-4 pb-4 space-y-3">
              <p className="text-xs text-gray-500">
                Sentences the extractor did not treat as checkable facts, usually forecasts without a
                source, opinions, recommendations or general possibilities. Sources often cannot confirm
                or refute them, but you can tick any you want verified as written.
              </p>
              {skippedIndices.map(renderClaim)}
            </div>
          )}
        </div>
      )}

      {extracted.length > maxVerifiable && (
        <div className="bg-yellow-50 border border-yellow-200 rounded p-3 mb-4">
          <p className="text-sm text-yellow-800">
            <strong>Note:</strong> Only {maxVerifiable} claims can be verified in {mode} mode.{' '}
            {extractedData.total_extracted - maxVerifiable} claim{extractedData.total_extracted - maxVerifiable !== 1 ? 's' : ''} cannot be selected.
          </p>
        </div>
      )}

      {totalPages > 1 && (
        <div className="flex items-center justify-center gap-2 mb-4">
          <button
            onClick={() => setCurrentPage((prev) => Math.max(0, prev - 1))}
            disabled={currentPage === 0 || disabled}
            className="flex items-center gap-1 px-3 py-2 text-sm bg-gray-100 text-gray-700 rounded hover:bg-gray-200 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <ChevronLeft className="h-4 w-4" />
            Previous
          </button>
          <span className="text-sm text-gray-600 px-4">
            Page {currentPage + 1} of {totalPages}
          </span>
          <button
            onClick={() => setCurrentPage((prev) => Math.min(totalPages - 1, prev + 1))}
            disabled={currentPage === totalPages - 1 || disabled}
            className="flex items-center gap-1 px-3 py-2 text-sm bg-gray-100 text-gray-700 rounded hover:bg-gray-200 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            Next
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>
      )}

      <div className="flex items-center justify-between pt-4 border-t">
        <p className="text-sm text-gray-600">
          {selectedIndices.length === 0 ? (
            <span className="text-red-600 font-medium">Please select at least one claim to verify</span>
          ) : (
            <span>
              Ready to verify {selectedIndices.length} claim{selectedIndices.length !== 1 ? 's' : ''}
            </span>
          )}
        </p>
        <button
          onClick={handleVerify}
          disabled={disabled || selectedIndices.length === 0}
          className="px-6 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed font-medium"
        >
          Verify Selected Claims
        </button>
      </div>
    </div>
  )
}
