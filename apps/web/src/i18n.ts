import i18n from "i18next";
import { initReactI18next } from "react-i18next";

i18n.use(initReactI18next).init({
  lng: "zh-CN",
  fallbackLng: "zh-CN",
  interpolation: { escapeValue: false },
  resources: {
    "zh-CN": {
      translation: {
        appName: "AutoDemand",
        appTagline: "从需求到实现，逐层确认",
        projects: "项目",
        settings: "系统配置",
        newProject: "新建项目",
        modelSettings: "模型配置",
        architecture: "架构设计",
        approve: "确认当前设计",
        refine: "细化组件",
        implement: "实现组件",
        save: "保存",
        cancel: "取消",
      },
    },
  },
});

export default i18n;

