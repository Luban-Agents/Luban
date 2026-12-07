[English](atomic-skills.md) · [简体中文](atomic-skills.zh-CN.md)

# 64 atomic skills

Choose a capability area, then expand a category to find skill IDs and engineering names.

| [Perception and motion](#skills-perception-motion) | [Grasping and manipulation](#skills-manipulation) | [Navigation and observation](#skills-navigation-observation) |
| :---: | :---: | :---: |
| [![Arm joint motion in simulation](assets/skills/M05.png)](#skills-perception-motion) | [![Force-controlled grasp in simulation](assets/skills/G03.png)](#skills-manipulation) | [![Controlled vertical takeoff in simulation](assets/skills/F01.png)](#skills-navigation-observation) |

<a id="skills-perception-motion" name="skills-perception-motion"></a>

## Perception and motion

<details>
<summary><strong>Perception</strong> · <code>P</code> · 12 skills</summary>
<table>
  <thead><tr><th>ID</th><th>Engineering name</th><th>中文名称</th></tr></thead>
  <tbody>
    <tr><td><code>P01</code></td><td>Detect objects</td><td>目标检测</td></tr>
    <tr><td><code>P02</code></td><td>Segment instances</td><td>物体分割</td></tr>
    <tr><td><code>P03</code></td><td>Estimate object pose</td><td>物体位姿识别</td></tr>
    <tr><td><code>P04</code></td><td>Estimate depth</td><td>场景深度感知</td></tr>
    <tr><td><code>P05</code></td><td>Track object finite</td><td>阶段性目标跟踪</td></tr>
    <tr><td><code>P06</code></td><td>Classify object attributes</td><td>物体属性识别</td></tr>
    <tr><td><code>P07</code></td><td>Estimate affordances</td><td>可操作性分析</td></tr>
    <tr><td><code>P08</code></td><td>Estimate articulation</td><td>物体关节识别</td></tr>
    <tr><td><code>P09</code></td><td>Estimate object state</td><td>物体状态识别</td></tr>
    <tr><td><code>P10</code></td><td>Read force torque</td><td>力觉数据读取</td></tr>
    <tr><td><code>P11</code></td><td>Detect contact</td><td>接触检测</td></tr>
    <tr><td><code>P12</code></td><td>Read robot state</td><td>机器人状态读取</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>Motion control</strong> · <code>M</code> · 11 skills</summary>
<table>
  <thead><tr><th>ID</th><th>Engineering name</th><th>中文名称</th></tr></thead>
  <tbody>
    <tr><td><code>M01</code></td><td>Move ee linear</td><td>末端定距直线移动</td></tr>
    <tr><td><code>M02</code></td><td>Move ee waypoints</td><td>末端多点路径移动</td></tr>
    <tr><td><code>M03</code></td><td>Rotate ee in place</td><td>末端旋转</td></tr>
    <tr><td><code>M04</code></td><td>Move ee pose</td><td>末端移动</td></tr>
    <tr><td><code>M05</code></td><td>Move arm joints</td><td>机械臂关节调节</td></tr>
    <tr><td><code>M06</code></td><td>Hold ee pose</td><td>末端定时静止</td></tr>
    <tr><td><code>M08</code></td><td>Move base linear</td><td>底盘直线移动</td></tr>
    <tr><td><code>M09</code></td><td>Rotate base in place</td><td>底盘原地旋转</td></tr>
    <tr><td><code>M10</code></td><td>Stop robot motion</td><td>机器人减速停止</td></tr>
    <tr><td><code>M11</code></td><td>Move bimanual poses</td><td>双臂同步移动</td></tr>
    <tr><td><code>M12</code></td><td>Servo ee to target finite</td><td>视觉闭环微调</td></tr>
  </tbody>
</table>
</details>

<a id="skills-manipulation" name="skills-manipulation"></a>

## Grasping and manipulation

<details>
<summary><strong>Grasping and end effectors</strong> · <code>G</code> · 8 skills</summary>
<table>
  <thead><tr><th>ID</th><th>Engineering name</th><th>中文名称</th></tr></thead>
  <tbody>
    <tr><td><code>G01</code></td><td>Set parallel gripper width</td><td>夹爪开合度调节</td></tr>
    <tr><td><code>G03</code></td><td>Grasp parallel force</td><td>夹爪力控抓取</td></tr>
    <tr><td><code>G04</code></td><td>Set hand joint positions</td><td>灵巧手关节控制</td></tr>
    <tr><td><code>G05</code></td><td>Close hand grasp</td><td>灵巧手模式化抓握</td></tr>
    <tr><td><code>G09</code></td><td>Regulate grasp force</td><td>抓取力保持与调节</td></tr>
    <tr><td><code>G10</code></td><td>Hold gripper state</td><td>末端工具定时保持</td></tr>
    <tr><td><code>G11</code></td><td>Gripper zero calibration</td><td>夹爪零点标定</td></tr>
    <tr><td><code>G12</code></td><td>Gripper step-response self-test</td><td>夹爪响应性能自检</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>Object manipulation</strong> · <code>I</code> · 9 skills</summary>
<table>
  <thead><tr><th>ID</th><th>Engineering name</th><th>中文名称</th></tr></thead>
  <tbody>
    <tr><td><code>I01</code></td><td>Push object linear</td><td>物体直线推动</td></tr>
    <tr><td><code>I02</code></td><td>Pull object linear</td><td>物体直线拉动</td></tr>
    <tr><td><code>I04</code></td><td>Rotate object planar</td><td>物体平面旋拧</td></tr>
    <tr><td><code>I06</code></td><td>Translate held object vertical</td><td>抓取物垂直升降</td></tr>
    <tr><td><code>I08</code></td><td>Place held object</td><td>抓取物放置落位</td></tr>
    <tr><td><code>I09</code></td><td>Align held object</td><td>抓取物姿态对准</td></tr>
    <tr><td><code>I10</code></td><td>Insert held object</td><td>抓取物直线插装</td></tr>
    <tr><td><code>I11</code></td><td>Extract held object</td><td>抓取物直线拔出</td></tr>
    <tr><td><code>I12</code></td><td>Flip held object</td><td>抓取物空间翻转</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>Mechanism operation</strong> · <code>A</code> · 6 skills</summary>
<table>
  <thead><tr><th>ID</th><th>Engineering name</th><th>中文名称</th></tr></thead>
  <tbody>
    <tr><td><code>A01</code></td><td>Translate prismatic joint</td><td>滑动机构推拉</td></tr>
    <tr><td><code>A02</code></td><td>Rotate revolute joint</td><td>铰链机构开合</td></tr>
    <tr><td><code>A03</code></td><td>Turn rotary control</td><td>旋钮与阀门旋转</td></tr>
    <tr><td><code>A04</code></td><td>Press button</td><td>按钮按压操作</td></tr>
    <tr><td><code>A05</code></td><td>Set discrete switch</td><td>多挡位开关调节</td></tr>
    <tr><td><code>A07</code></td><td>Set latch state</td><td>机械锁扣开合</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>Tool use</strong> · <code>T</code> · 2 skills</summary>
<table>
  <thead><tr><th>ID</th><th>Engineering name</th><th>中文名称</th></tr></thead>
  <tbody>
    <tr><td><code>T04</code></td><td>Wipe tool stroke</td><td>工具单次擦拭</td></tr>
    <tr><td><code>T08</code></td><td>Dispense dosed</td><td>工具定量加注</td></tr>
  </tbody>
</table>
</details>

<a id="skills-navigation-observation" name="skills-navigation-observation"></a>

## Navigation and observation

<details>
<summary><strong>Navigation</strong> · <code>N</code> · 6 skills</summary>
<table>
  <thead><tr><th>ID</th><th>Engineering name</th><th>中文名称</th></tr></thead>
  <tbody>
    <tr><td><code>N01</code></td><td>Estimate self pose finite</td><td>机器人局部定位</td></tr>
    <tr><td><code>N02</code></td><td>Build local occupancy snapshot</td><td>局部障碍物建图</td></tr>
    <tr><td><code>N03</code></td><td>Infer navigation region</td><td>地面与低空可通行区检测</td></tr>
    <tr><td><code>N04</code></td><td>Observe landing patch</td><td>备选降落区地形评估</td></tr>
    <tr><td><code>N05</code></td><td>Follow ground path segment</td><td>局部路径跟踪行驶</td></tr>
    <tr><td><code>N06</code></td><td>Align base to dock</td><td>底盘对接对准</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>Flight control</strong> · <code>F</code> · 8 skills</summary>
<table>
  <thead><tr><th>ID</th><th>Engineering name</th><th>中文名称</th></tr></thead>
  <tbody>
    <tr><td><code>F01</code></td><td>Takeoff vertical</td><td>受控垂直起飞</td></tr>
    <tr><td><code>F02</code></td><td>Land vertical</td><td>定点精准降落</td></tr>
    <tr><td><code>F03</code></td><td>Hover finite</td><td>定点定时悬停</td></tr>
    <tr><td><code>F04</code></td><td>Fly to local waypoint</td><td>单航点直线飞行</td></tr>
    <tr><td><code>F05</code></td><td>Follow air trajectory segment</td><td>空中局部轨迹跟踪</td></tr>
    <tr><td><code>F06</code></td><td>Rotate air yaw in place</td><td>悬停机头转向</td></tr>
    <tr><td><code>F07</code></td><td>Follow terrain segment</td><td>仿地定高飞行</td></tr>
    <tr><td><code>F08</code></td><td>Brake aircraft to hold</td><td>空中减速悬停</td></tr>
  </tbody>
</table>
</details>

<details>
<summary><strong>Gimbal and image capture</strong> · <code>U</code> · 2 skills</summary>
<table>
  <thead><tr><th>ID</th><th>Engineering name</th><th>中文名称</th></tr></thead>
  <tbody>
    <tr><td><code>U01</code></td><td>Set gimbal orientation</td><td>云台角度调节</td></tr>
    <tr><td><code>U02</code></td><td>Capture geotagged frame</td><td>带位姿图像采集</td></tr>
  </tbody>
</table>
</details>
