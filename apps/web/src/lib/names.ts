const SHOWN = 10;

/** The first few, and how many more. Fifty names hide what stands below them. */
export function some(names: string[], all = names.length): string {
  const more = all - Math.min(names.length, SHOWN);
  return names.slice(0, SHOWN).join(", ") + (more > 0 ? ` and ${more} more` : "");
}

export function people(count: number): string {
  return count === 1 ? "1 person" : `${count} people`;
}

/** A role and where it comes from. Of several groups we say that it is their highest: which
 * of them gives it is on the page where groups have their roles. */
export function byGroups(role: string, groups: string[]): string {
  return groups.length === 1
    ? `${role} with the group ${groups[0]}`
    : `${role}, the highest role of the groups ${groups.join(", ")}`;
}
