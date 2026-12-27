"""Bind third-party risk to this turn's admitted evidence before storage.

An emotional response to an earlier event is legitimate. It is not new
evidence of a rival. Never derive the presence of a third party from sadness,
anxiety, remembered facts, a discarded classification or a model's score.
"""

from ..memory.models import Perspective


def bind_exposure(mind: Perspective, event: str | None, review: int | None,
                  trace: dict, *, parent: str | None = None) -> Perspective:
    """Resolve the evidence component only. No direct affect or state writes."""
    if event == "apology":
        # The verified parent is bound once here. It may be outside the next
        # incremental replay window. No model output can supply this decision.
        trace["apology_repairs_threat"] = parent == "betrayal"
        mind = mind.model_copy(update={"repairs_threat": parent == "betrayal"})
    proposed = round(mind.threat * 9)
    if event not in ("betrayal", "attraction"):
        # Only an admitted self-report of overlapping relationships or a
        # jointly grounded object of attraction can add a third-party impulse.
        if not proposed and not review:
            return mind
        selected, source = 0, "no_new_evidence"
    elif proposed:
        selected, source = proposed, "appraisal"
    elif review:
        selected, source = review, "independent_review"
    elif event == "betrayal":
        # Both readings already agree that an actual involvement was disclosed.
        # Recover its adverse magnitude from this appraisal. A single tick is
        # the smallest representable nonzero exposure if both measures are flat.
        # Relevance, intensity and individual sensitivity still govern impact.
        selected = max(1, -round(mind.valence * 9), -(mind.reliability or 0))
        source = "adverse_appraisal" if mind.valence < 0 or (mind.reliability or 0) < 0 else "exposure_only"
    else:
        # Attraction is a time-limited hypothesis. Both readers may judge
        # that there is no risk. Never infer betrayal or lower trust from it.
        selected, source = 0, "hypothesis_only"
    trace["threat_assessment"] = dict(event=event or "none", proposed=proposed, review=review,
                                      selected=selected, source=source)
    return mind.model_copy(update={"threat": selected / 9})
