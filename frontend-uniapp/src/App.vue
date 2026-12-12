<script setup lang="ts">
import { onLaunch } from "@dcloudio/uni-app";

onLaunch(() => {
  console.log("MACC Industrial Agent Demo Launch");
});
</script>

<style lang="scss">
@use '@wot-ui/ui/styles/theme/index.scss' as *;
@use './theme/shadcn.scss' as *;
</style>

<style>
@import "./styles/industrial.css";
</style>
