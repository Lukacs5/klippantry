<template>
    <panel :icon="icon" :title="$t(`Panels.KlippantryPanel.${headline}`)" :collapsible="true" :card-class="`klippantry-${view}-panel`">
        <v-card-text>
            <div ref="box" class="kp" />
        </v-card-text>
    </panel>
</template>

<script lang="ts">
import Component from 'vue-class-component'
import { Mixins, Prop, Ref, Watch } from 'vue-property-decorator'
import BaseMixin from '@/components/mixins/base'
import Panel from '@/components/ui/Panel.vue'
import { mdiBellCheckOutline } from '@mdi/js'
import { mount } from '@/klippantry'

@Component({ components: { Panel } })
export default class KlippantryPanel extends Mixins(BaseMixin) {
    @Prop({ default: 'attention' }) declare readonly view: string
    @Prop({ default: 'Headline' }) declare readonly headline: string
    @Prop({ default: mdiBellCheckOutline }) declare readonly icon: string
    @Ref('box') readonly box!: HTMLDivElement

    end: (() => void) | null = null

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

    @Watch('language')
    @Watch('printerPath')
    show() {
        this.end?.()
        this.end = mount(this.box, {
            view: this.view,
            path: this.printerPath,
            language: this.language,
            quiet: true,
            go: (path) => this.$router.push(path),
        })
    }
}
</script>
