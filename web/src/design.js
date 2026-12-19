// Page names and role groups follow the checked-in V3 HTML prototype.
export const ROLE_META={
 user:{name:'普通用户',avatar:'U',groups:[['个人空间',[['home','⌂','工作台'],['books','▤','我的书籍'],['tasks','◷','蒸馏任务'],['cards','▧','我的知识卡片'],['search','⌕','知识检索']]],['知识共享',[['shared','◇','共享知识库'],['submissions','↗','我的共享申请']]],['个人设置',[['exports','⇩','导入与导出'],['settings','⚙','账号与配额']]]]},
 reviewer:{name:'内容审核员',avatar:'R',groups:[['审核工作台',[['reviewHome','⌂','审核概览'],['queue','▤','共享审核队列'],['reviewHistory','◷','审核记录']]],['共享内容',[['shared','◇','共享知识库']]]]},
 admin:{name:'系统管理员',avatar:'A',groups:[['平台管理',[['adminHome','⌂','管理总览'],['users','♙','用户管理'],['workspaces','▦','工作空间管理']]],['内容治理',[['queue','▤','共享审核管理'],['sharedAdmin','◇','共享知识管理']]],['平台配置',[['models','⚙','模型与配额'],['adminTasks','◷','任务管理'],['audit','⌕','审计与操作记录']]]]},
 ops:{name:'运维管理员',avatar:'O',groups:[['账号与空间',[['users','♙','用户管理'],['workspaces','▦','工作空间管理']]],['运行运维',[['opsHome','⌂','运行总览'],['adminTasks','◷','任务队列'],['health','▦','服务健康'],['backups','⇩','备份状态']]]]},
 auditor:{name:'安全审计员',avatar:'S',groups:[['安全治理',[['auditHome','⌂','审计概览'],['audit','⌕','安全审计事件'],['accessReview','♙','受控访问记录']]]]}
};
export const PAGE_META={
 home:['PERSONAL WORKSPACE','早上好，欢迎回到 BrainHub','你的私人知识空间。原始资料、任务和未发布卡片默认仅你本人可见。'],
 books:['MY LIBRARY','我的书籍与资料','管理个人上传的原始书籍、文档和解析状态。文件保存在服务端私人对象存储。'],
 tasks:['DISTILL JOBS','蒸馏任务','异步处理书籍解析、章节切分、模型蒸馏和证据对齐。任务进度由服务端保存，可跨设备继续查看。'],
 cards:['PRIVATE KNOWLEDGE','我的知识卡片','管理 AI 蒸馏产生的私人草稿和正式知识。卡片正文、证据、来源与关系均属于当前私人空间。'],
 search:['KNOWLEDGE SEARCH','知识检索','分别检索私人知识与平台共享知识。服务端必须先执行权限过滤，再进行全文和向量检索。'],
 shared:['SHARED KNOWLEDGE','共享知识库','浏览经过用户主动申请、平台审核后发布的独立共享知识版本。'],
 submissions:['SHARING REQUESTS','我的共享申请','跟踪你主动提交的卡片审核状态。审核员只能查看你提交的申请快照。'],
 exports:['DATA PORTABILITY','导入与导出','将私人知识导出为 Markdown/ZIP，便于离线阅读和长期迁移。导入需先预览差异再确认。'],
 settings:['ACCOUNT & QUOTA','账号与配额','查看账号安全、当前私人空间和个人使用额度。'],
 reviewHome:['REVIEW CENTER','审核工作台','处理用户主动提交的共享快照。审核权限不等于私人工作空间浏览权限。'],
 queue:['SHARING GOVERNANCE','共享审核队列','只显示用户主动提交的共享申请快照。审核操作必须记录审核人、时间、结论和意见。'],
 reviewHistory:['REVIEW LOG','审核记录','查看本人处理过的共享申请及审核意见。'],
 adminHome:['PLATFORM ADMIN','平台管理总览','管理平台账号、空间、共享知识、模型配置和业务配额。'],
 users:['IDENTITY MANAGEMENT','用户管理','管理账号状态与角色授权。角色变更、禁用和重置操作需记录审计。'],
 workspaces:['WORKSPACE ADMIN','工作空间管理','查看空间状态、容量和成员元数据。私人正文默认不在管理列表中展示。'],
 sharedAdmin:['SHARED CONTENT','共享知识管理','管理已经审核发布的共享卡片、发布版本和撤回状态。'],
 models:['MODEL GOVERNANCE','模型与配额','配置模型网关供应商、路由策略和用户配额。模型密钥只保存在服务端。'],
 adminTasks:['TASK OPERATIONS','任务管理','查看任务队列、执行状态、耗时和错误码。运维视图默认不展示私人文档正文。'],
 audit:['AUDIT EVENTS','安全审计事件','按用户、资源、操作和结果检索审计记录。敏感字段应脱敏。'],
 opsHome:['OPERATIONS','运行总览','运维角色只查看运行元数据、服务健康和任务状态，不默认读取私人知识正文。'],
 health:['SERVICE HEALTH','服务健康','检查服务可用性、依赖连接、资源水位和最近错误。'],
 backups:['BACKUP & RECOVERY','备份状态','检查 PostgreSQL、对象存储、归档和配置备份，定期执行恢复演练。'],
 auditHome:['SECURITY AUDIT','安全审计概览','审计跨空间访问拒绝、敏感操作、受控支持访问和异常身份行为。'],
 accessReview:['BREAK-GLASS ACCESS','受控访问记录','审查特殊原因访问私人数据的申请，核对工单、理由、审批人、对象和时间限制。']
};
export function statePresentation(value){
 const states={queued:['排队中','blue'],running:['处理中','blue'],succeeded:['已完成','green'],failed:['失败','red'],cancelled:['已取消',''],active:['正常','green'],archived:['已归档',''],review:['待审核','amber'],pending:['待审核','amber'],in_review:['审核中','blue'],approved:['已通过','green'],returned:['退回修改','red'],rejected:['已拒绝','red'],withdrawn:['已撤回',''],superseded:['已被新版本替代',''],disabled:['已禁用','red'],locked:['已锁定','amber'],'待审核':['待审核','amber'],'有新待审修订':['有新待审修订','amber'],'已核验待发布':['已核验待发布','blue'],'当前修订已发布':['当前修订已发布','green'],'已归档':['已归档','']};
 if(value==='草稿')return ['草稿','amber'];if(value==='正式')return ['正式','green'];
 return states[value]||[value||'未知',''];
}
