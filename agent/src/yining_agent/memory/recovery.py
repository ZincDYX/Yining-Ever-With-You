"""Bind background review to source coordinates, without granting any revision rights."""
from dataclasses import dataclass

from .anchors import locate
from .continuations import original_pair
from .facts import EXPERIENCE, PROPOSAL
from .subjects import bound_to


def local_units(units, subject, literal):
    """An equal value in another person's clause is not a second citation."""
    return [key for key, part in units.items()
            if locate(literal, part) and (owner := locate(subject, part)) and bound_to(owner, part)]


@dataclass(frozen=True)
class Anchor:
    """A validated same-turn excerpt. Only an extension of this exact record is allowed."""
    record_id: str
    lead: str
    detail: str
    subject: str
    excerpt: str
    # An ordinary detail is a separate field. Its lead only supplies the
    # owner. It never extends or replaces the earlier record.
    literal: str = ""

    def current(self, rows):
        if self.literal:
            return any(r.id == self.record_id and r.status == "active" and r.binding
                       and r.binding.subject == self.subject and r.binding.literal == self.literal
                       and r.source_kind not in (EXPERIENCE, PROPOSAL) for r in rows)
        return any(r.id == self.record_id and r.status == "active" and r.source_kind == EXPERIENCE
                   and r.binding and r.binding.subject == self.subject and r.content == self.excerpt
                   for r in rows)


def property_leads(rows, job, units):
    """Only a confirmed same-turn assertion may supply a missing subject."""
    leads = {}
    for r in rows:
        b = r.binding
        if (not b or r.status != "active" or r.expires_at or r.source_kind in (EXPERIENCE, PROPOSAL)
                or r.kind not in ("note", "preference") or r.day != job.date_number
                or (r.profile_id, r.session_id, r.turn_id) != (job.profile_id, job.session_id, job.turn_id)):
            continue
        refs = local_units(units, b.subject, b.literal)
        if len(refs) == 1 and refs[0] not in job.rejected:
            leads.setdefault(refs[0], []).append(r)
    return {k: group[0] for k, group in leads.items() if len(group) == 1}


def partition(rows, job, units, eligible):
    """Remove already committed clauses. Reuse only a verified subject, never a vetoed text.

    The source remains immutable and a job's write scope can only shrink. A
    later lease can refer to a completed lead solely to extend that one event.
    """
    covered = set()
    anchors = {}
    for row in rows:
        b = row.binding
        if (not b or row.status != "active" or row.day != job.date_number
                or row.kind not in ("note", "preference") or row.source_kind == PROPOSAL
                or (row.profile_id, row.session_id, row.turn_id)
                != (job.profile_id, job.session_id, job.turn_id)):
            continue
        if row.source_kind != EXPERIENCE:
            refs = local_units(units, b.subject, b.literal)
            if len(refs) == 1:
                covered.update(refs)
            continue
        if job.text.count(row.content) != 1:
            continue
        refs = [key for key, part in units.items() if part in row.content and job.text.count(part) == 1]
        covered.update(refs)
        if len(refs) != 1 or units[refs[0]] != row.content or not bound_to(b.subject, row.content):
            continue
        lead = refs[0]
        detail = f"u{int(lead[1:]) + 1}"
        if lead not in job.rejected and detail in eligible and original_pair(
                units, ((lead, detail, b.subject),), job.text):
            anchors.setdefault(detail, []).append(Anchor(row.id, lead, detail, b.subject, row.content))
    remaining = {key: part for key, part in eligible.items() if key not in covered}
    return remaining, {k: group[0] for k, group in anchors.items() if len(group) == 1 and k in remaining}


def extension(item, anchors):
    """A partial review must name the exact lead and the single unresolved next unit."""
    if item.domain != "experience" or len(item.units) != 2:
        return None
    lead, detail = item.units
    anchor = anchors.get(detail)
    if anchor and anchor.lead == lead and anchor.subject == item.subject:
        return anchor
