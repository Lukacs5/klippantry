<template>
    <v-btn icon tile :title="`${$t('App.TopBar.Search')} (${keys})`" class="kp-search-button" @click="open">
        <v-icon>{{ mdiMagnify }}</v-icon>
    </v-btn>
</template>

<script lang="ts">
import Component from 'vue-class-component'
import { Mixins } from 'vue-property-decorator'
import { mdiMagnify } from '@mdi/js'
import NavigationMixin from '@/components/mixins/navigation'
import { search } from '@/klippantry'
import { PrinterStateMacro } from '@/store/printer/types'

@Component
export default class KlippantrySearch extends Mixins(NavigationMixin) {
    mdiMagnify = mdiMagnify
    end: (() => void) | null = null

    get keys() {
        return /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘K' : 'Ctrl+K'
    }

    mounted() {
        window.addEventListener('keydown', this.pressed)
        window.addEventListener('klippantry-edit', this.asked)
    }

    beforeDestroy() {
        window.removeEventListener('keydown', this.pressed)
        window.removeEventListener('klippantry-edit', this.asked)
        this.end?.()
    }

    pressed(event: KeyboardEvent) {
        if (event.key.toLowerCase() !== 'k' || !(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return
        // An open window, such as the file editor, keeps the key for itself.
        if (document.querySelector('.v-dialog--active, dialog[open]')) return
        event.preventDefault()
        this.open()
    }

    open() {
        // The macros panel leaves these out too, and without Klipper there is nothing to run.
        const hidden = (this.$store.state.gui?.macros?.hiddenMacros ?? []).map((name: string) => name.toLowerCase())
        const macros: PrinterStateMacro[] =
            this.klippy_state === 'ready'
                ? this.$store.getters['printer/macros'].filter(
                      (macro: PrinterStateMacro) => !hidden.includes(macro.name.toLowerCase())
                  )
                : []
        this.end = search({
            pages: this.visibleNaviPoints.flatMap((point) =>
                point.to ? [{ title: String(point.title), to: point.to }] : []
            ),
            macros: macros.map((macro) => ({ name: macro.name, description: macro.description ?? '' })),
            go: (path) => {
                if (path !== this.$route.path) this.$router.push(path)
            },
            run: (name) => this.$store.dispatch('printer/sendGcode', name),
            edit: this.edit,
            busy: () => ['printing', 'paused'].includes(this.$store.state.printer?.print_stats?.state ?? ''),
        })
    }

    /** One of Klippantry's own pages points at a line. */
    asked(event: Event) {
        const { file, line } = (event as CustomEvent<{ file: string; line: number }>).detail
        this.edit(file, line)
    }

    edit(file: string, line: number) {
        const parts = file.split('/')
        this.$store.dispatch('editor/openFile', {
            root: 'config',
            filename: parts.pop() ?? '',
            path: parts.join('/'),
            size: 0,
            permissions: 'rw',
            line,
        })
    }
}
</script>
