[English](atomic-skills.md) · [简体中文](atomic-skills.zh-CN.md)

# 64 项原子技能

按能力浏览，展开分类即可查看技能编号和工程名称。

| [感知与运动](#skills-perception-motion) | [抓取与操作](#skills-manipulation) | [导航与观测](#skills-navigation-observation) |
| :---: | :---: | :---: |
| [![仿真中的机械臂关节调节](assets/skills/M05.png)](#skills-perception-motion) | [![仿真中的夹爪力控抓取](assets/skills/G03.png)](#skills-manipulation) | [![仿真中的受控垂直起飞](assets/skills/F01.png)](#skills-navigation-observation) |

<a id="skills-perception-motion" name="skills-perception-motion"></a>

## 感知与运动

<details>
<summary><strong>感知</strong> · <code>P</code> · 12 项</summary>
<table>
  <thead><tr><th>编号</th><th>工程名称</th></tr></thead>
  <tbody>
    <tr><td><code>P01</code></td><td>目标检测</td></tr>
    <tr><td><code>P02</code></td><td>物体分割</td></tr>
    <tr><td><code>P03</code></td><td>物体位姿识别</td></tr>
    <tr><td><code>P04</code></td><td>场景深度感知</td></tr>
    <tr><td><code>P05</code></td><td>阶段性目标跟踪</td></tr>
    <tr><td><code>P06</code></td><td>物体属性识别</td></tr>
    <tr><td><code>P07</code></td><td>可操作性分析</td></tr>
    <tr><td><code>P08</code></td><td>物体关节识别</td></tr>
    <tr><td><code>P09</code></td><td>物体状态识别</td></tr>
    <tr><td><code>P10</code></td><td>力觉数据读取</td></tr>
    <tr><td><code>P11</code></td><td>接触检测</td></tr>
    <tr><td><code>P12</code></td><td>机器人状态读取</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>运动控制</strong> · <code>M</code> · 11 项</summary>
<table>
  <thead><tr><th>编号</th><th>工程名称</th></tr></thead>
  <tbody>
    <tr><td><code>M01</code></td><td>末端定距直线移动</td></tr>
    <tr><td><code>M02</code></td><td>末端多点路径移动</td></tr>
    <tr><td><code>M03</code></td><td>末端旋转</td></tr>
    <tr><td><code>M04</code></td><td>末端移动</td></tr>
    <tr><td><code>M05</code></td><td>机械臂关节调节</td></tr>
    <tr><td><code>M06</code></td><td>末端定时静止</td></tr>
    <tr><td><code>M08</code></td><td>底盘直线移动</td></tr>
    <tr><td><code>M09</code></td><td>底盘原地旋转</td></tr>
    <tr><td><code>M10</code></td><td>机器人减速停止</td></tr>
    <tr><td><code>M11</code></td><td>双臂同步移动</td></tr>
    <tr><td><code>M12</code></td><td>视觉闭环微调</td></tr>
  </tbody>
</table>
</details>

<a id="skills-manipulation" name="skills-manipulation"></a>

## 抓取与操作

<details>
<summary><strong>抓取与末端工具</strong> · <code>G</code> · 8 项</summary>
<table>
  <thead><tr><th>编号</th><th>工程名称</th></tr></thead>
  <tbody>
    <tr><td><code>G01</code></td><td>夹爪开合度调节</td></tr>
    <tr><td><code>G03</code></td><td>夹爪力控抓取</td></tr>
    <tr><td><code>G04</code></td><td>灵巧手关节控制</td></tr>
    <tr><td><code>G05</code></td><td>灵巧手模式化抓握</td></tr>
    <tr><td><code>G09</code></td><td>抓取力保持与调节</td></tr>
    <tr><td><code>G10</code></td><td>末端工具定时保持</td></tr>
    <tr><td><code>G11</code></td><td>夹爪零点标定</td></tr>
    <tr><td><code>G12</code></td><td>夹爪响应性能自检</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>物体操作</strong> · <code>I</code> · 9 项</summary>
<table>
  <thead><tr><th>编号</th><th>工程名称</th></tr></thead>
  <tbody>
    <tr><td><code>I01</code></td><td>物体直线推动</td></tr>
    <tr><td><code>I02</code></td><td>物体直线拉动</td></tr>
    <tr><td><code>I04</code></td><td>物体平面旋拧</td></tr>
    <tr><td><code>I06</code></td><td>抓取物垂直升降</td></tr>
    <tr><td><code>I08</code></td><td>抓取物放置落位</td></tr>
    <tr><td><code>I09</code></td><td>抓取物姿态对准</td></tr>
    <tr><td><code>I10</code></td><td>抓取物直线插装</td></tr>
    <tr><td><code>I11</code></td><td>抓取物直线拔出</td></tr>
    <tr><td><code>I12</code></td><td>抓取物空间翻转</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>机构操作</strong> · <code>A</code> · 6 项</summary>
<table>
  <thead><tr><th>编号</th><th>工程名称</th></tr></thead>
  <tbody>
    <tr><td><code>A01</code></td><td>滑动机构推拉</td></tr>
    <tr><td><code>A02</code></td><td>铰链机构开合</td></tr>
    <tr><td><code>A03</code></td><td>旋钮与阀门旋转</td></tr>
    <tr><td><code>A04</code></td><td>按钮按压操作</td></tr>
    <tr><td><code>A05</code></td><td>多挡位开关调节</td></tr>
    <tr><td><code>A07</code></td><td>机械锁扣开合</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>工具使用</strong> · <code>T</code> · 2 项</summary>
<table>
  <thead><tr><th>编号</th><th>工程名称</th></tr></thead>
  <tbody>
    <tr><td><code>T04</code></td><td>工具单次擦拭</td></tr>
    <tr><td><code>T08</code></td><td>工具定量加注</td></tr>
  </tbody>
</table>
</details>

<a id="skills-navigation-observation" name="skills-navigation-observation"></a>

## 导航与观测

<details>
<summary><strong>导航</strong> · <code>N</code> · 6 项</summary>
<table>
  <thead><tr><th>编号</th><th>工程名称</th></tr></thead>
  <tbody>
    <tr><td><code>N01</code></td><td>机器人局部定位</td></tr>
    <tr><td><code>N02</code></td><td>局部障碍物建图</td></tr>
    <tr><td><code>N03</code></td><td>地面与低空可通行区检测</td></tr>
    <tr><td><code>N04</code></td><td>备选降落区地形评估</td></tr>
    <tr><td><code>N05</code></td><td>局部路径跟踪行驶</td></tr>
    <tr><td><code>N06</code></td><td>底盘对接对准</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>飞行控制</strong> · <code>F</code> · 8 项</summary>
<table>
  <thead><tr><th>编号</th><th>工程名称</th></tr></thead>
  <tbody>
    <tr><td><code>F01</code></td><td>受控垂直起飞</td></tr>
    <tr><td><code>F02</code></td><td>定点精准降落</td></tr>
    <tr><td><code>F03</code></td><td>定点定时悬停</td></tr>
    <tr><td><code>F04</code></td><td>单航点直线飞行</td></tr>
    <tr><td><code>F05</code></td><td>空中局部轨迹跟踪</td></tr>
    <tr><td><code>F06</code></td><td>悬停机头转向</td></tr>
    <tr><td><code>F07</code></td><td>仿地定高飞行</td></tr>
    <tr><td><code>F08</code></td><td>空中减速悬停</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>云台与图像采集</strong> · <code>U</code> · 2 项</summary>
<table>
  <thead><tr><th>编号</th><th>工程名称</th></tr></thead>
  <tbody>
    <tr><td><code>U01</code></td><td>云台角度调节</td></tr>
    <tr><td><code>U02</code></td><td>带位姿图像采集</td></tr>
  </tbody>
</table>
</details>
