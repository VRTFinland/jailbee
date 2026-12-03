import {createApp} from "vue"
import App from "./App.vue"
import {DASHBOARD, Dashboard} from "./dashboard"
import {createAppRouter} from "./router"
import {sessionLock} from "./sessionLock"
import {startSettings} from "./settings"
import {startMermaid} from "./mermaid"
import {DashboardSocket} from "./socket"
import "./styles/tokens.css"
import "./styles/base.css"
import "./styles/highlight.css"
import "./styles/output.css"

startSettings()
createApp(App)
    .use(createAppRouter(undefined, {lock: sessionLock}))
    .provide(DASHBOARD, new Dashboard((handlers) => new DashboardSocket(handlers)))
    .mount("#app")
startMermaid(document.body)
