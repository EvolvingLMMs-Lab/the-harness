// What the edit form sends: only what was changed. The start and the end are those of the occurrence in the form, and one that
// was changed goes with the other, which stays where the form shows it. An entry without an end gets none from a new start.
export function editedFields(fields, was, hasEnd = true) {
    const changed = Object.fromEntries(Object.entries(fields).filter(([name, value]) => value !== was[name]))
    if ('at' in changed && !('until' in changed) && hasEnd) changed.until = was.until
    if ('until' in changed && !('at' in changed)) changed.at = was.at
    return changed
}
