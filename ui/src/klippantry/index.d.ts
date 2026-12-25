export interface KlippantryView {
    view: string
    kind?: string
    id?: string
    path: string
    language: string
    quiet?: boolean
    /** Called when this view has taken the place of the one before. */
    shown?: () => void
    go: (path: string) => void
}
/** Shows a view inside the element; the returned function ends it. With `next` it stays in sight until another one is ready. */
export function mount(el: Element, options: KlippantryView): (next?: boolean) => void
export function search(given: {
    pages: { title: string; to: string }[]
    macros: { name: string; description: string }[]
    go: (path: string) => void
    run: (macro: string) => void
    edit: (file: string, line: number) => void
    /** Is the printer printing or paused at this moment? */
    busy: () => boolean
}): () => void
export function infill(el: HTMLElement, category: string, id?: string): HTMLElement
/** Names of the infill patterns that can be a page background. */
export const patterns: string[]
/** CSS image of a pattern drawn with lines of the given color. */
export function pattern(name: string, color: string): string
export function listen(options: Pick<KlippantryView, 'path' | 'language' | 'go'>): () => void
