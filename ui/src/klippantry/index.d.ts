export interface KlippantryView {
    view: string
    kind?: string
    id?: string
    path: string
    language: string
    quiet?: boolean
    go: (path: string) => void
}
/** Shows a view inside the element; the returned function ends it. */
export function mount(el: Element, options: KlippantryView): () => void
export function infill(el: HTMLElement, category: string, id?: string): HTMLElement
/** Names of the infill patterns that can be a page background. */
export const patterns: string[]
/** CSS image of a pattern drawn with lines of the given color. */
export function pattern(name: string, color: string): string
export function listen(options: Pick<KlippantryView, 'path' | 'language' | 'go'>): () => void
