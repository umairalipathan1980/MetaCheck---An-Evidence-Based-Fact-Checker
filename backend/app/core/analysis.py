"""
MetaCheck Analysis Classes

Metacognitive tracking for the fact-checking workflow.
"""

from datetime import datetime
from typing import List, Optional

from app.core.models import (
    Evidence,
    MetacognitiveStep,
    ContradictionDetection,
)


# ============================================================================
# METACOGNITIVE TRACKER
# ============================================================================

class MetacognitiveTracker:
    """
    Tracks reasoning steps and detects contradictions.
    Provides transparency into the fact-checking process.
    """

    def __init__(self):
        self.steps: List[MetacognitiveStep] = []
        self.evidence_collected: List[Evidence] = []

    def add_step(self, agent: str, action: str, reasoning: str, confidence: Optional[float] = None):
        """Add a reasoning step to the tracking history"""
        step = MetacognitiveStep(
            timestamp=datetime.now(),
            agent=agent,
            action=action,
            reasoning=reasoning,
            confidence=confidence
        )
        self.steps.append(step)

    def add_evidence(self, evidence: Evidence):
        """Track collected evidence"""
        self.evidence_collected.append(evidence)

    def detect_contradictions(
        self, supporting: List[Evidence], refuting: List[Evidence]
    ) -> ContradictionDetection:
        """Report disagreement between sources that count toward the verdict.

        Takes only eligible sources (credible, judged as addressing the claim),
        so weak or off-topic sources never create a contradiction.
        """
        if not supporting or not refuting:
            return ContradictionDetection(detected=False)

        contradicting_sources = [
            f"{e.source_name} (supports, cred={e.credibility_score:.2f})" for e in supporting
        ] + [
            f"{e.source_name} (refutes, cred={e.credibility_score:.2f})" for e in refuting
        ]
        severity = "major" if len(supporting) >= 2 and len(refuting) >= 2 else "moderate"
        return ContradictionDetection(
            detected=True,
            contradicting_sources=contradicting_sources,
            description=(
                f"Found {len(supporting)} credible sources (>=0.7) supporting and "
                f"{len(refuting)} credible sources refuting the claim."
            ),
            severity=severity,
        )

    def get_reasoning_path(self) -> str:
        """Generate a human-readable reasoning path"""
        if not self.steps:
            return "No reasoning steps recorded."

        path = "Reasoning Path:\n"
        for i, step in enumerate(self.steps, 1):
            path += f"\n{i}. [{step.agent}] {step.action}\n"
            path += f"   Reasoning: {step.reasoning}\n"
            if step.confidence is not None:
                path += f"   Confidence: {step.confidence:.2f}\n"

        return path
