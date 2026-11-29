/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

/** 收机人查看处置单时的归档判断：先继续校准还是可以直接归档。 */
export type ArchiveReadiness = {
  处置单号: string
  处置单状态: string
  可直接归档: boolean
  仍须确认: boolean
  校准当前状态: string
  校准交接状态: string
  建议: string
  本轮校准: Record<string, string | number | boolean> | null
  归档后保留校准事实: Record<string, string | number>
}

/** 回收处置单：不属于业务模块，前端单独渲染。 */
export type HandoverRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  处置单号: string
  设备编号: string
  设备类型: string
  部署站点: string
  原部署记录: number
  校准编号: string | number
  校准项目: string
  校准交接状态: string
  回执编号: string
  回执暂扣: boolean
  暂扣原因: string
  交接人: string
  接手人: string
  校准已移交: boolean
  下一步建议: string
  归档判断: ArchiveReadiness | null
  归档后保留校准事实: Record<string, string | number>
  可执行动作: string[]
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
