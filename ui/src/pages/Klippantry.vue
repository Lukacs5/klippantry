<template>
    <div ref="view" class="kp" />
</template>

<script lang="ts">
import Component from 'vue-class-component'
import { Mixins, Ref, Watch } from 'vue-property-decorator'
import BaseMixin from '@/components/mixins/base'
import { mount } from '@/klippantry'

/** One page for all of Klippantry's views; the first part of the address names the view. */
@Component
export default class PageKlippantry extends Mixins(BaseMixin) {
    @Ref('view') readonly view!: HTMLDivElement

    end: ((next?: boolean) => void) | null = null

    get language(): string {
        return this.$store.state.gui.general.language
    }

    get printerPath(): string {
        return this.$store.state.socket.path ?? ''
    }

    mounted() {
        this.show()
    }

    beforeDestroy() {
        this.end?.()
    }

    @Watch('$route')
    @Watch('language')
    @Watch('printerPath')
    show() {
        this.end?.(true)
        const { kind, id } = this.$route.params
        this.end = mount(this.view, {
            view: this.$route.name ?? '',
            kind,
            id,
            path: this.printerPath,
            language: this.language,
            go: (path) => {
                if (path !== this.$route.fullPath) this.$router.push(path)
            },
            shown: () => window.scrollTo(0, 0),
        })
    }
}
</script>
