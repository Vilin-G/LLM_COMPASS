import { createApp } from 'vue'
import { createPinia } from 'pinia'
import dayjs from 'dayjs'
import 'dayjs/locale/zh-cn'
import 'ant-design-vue/dist/reset.css'
import './styles/main.css'
import './styles/login.css'
import './styles/roles.css'
import App from './App.vue'

dayjs.locale('zh-cn')

createApp(App).use(createPinia()).mount('#app')
