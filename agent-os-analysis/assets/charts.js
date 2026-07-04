// Agent OS Analysis - Charts
(function() {
  var style = getComputedStyle(document.documentElement);
  var accent = style.getPropertyValue('--accent').trim();
  var accent2 = style.getPropertyValue('--accent2').trim();
  var ink = style.getPropertyValue('--ink').trim();
  var muted = style.getPropertyValue('--muted').trim();
  var rule = style.getPropertyValue('--rule').trim();
  var bg2 = style.getPropertyValue('--bg2').trim();

  // --- Radar Chart: Agent OS vs Industry Benchmark ---
  var chart = echarts.init(document.getElementById('chart-radar'), null, { renderer: 'svg' });

  var indicators = [
    { name: '桌面操控', max: 10 },
    { name: '浏览器自动化', max: 10 },
    { name: '语音交互', max: 10 },
    { name: '跨平台', max: 10 },
    { name: '记忆系统', max: 10 },
    { name: '多Agent协作', max: 10 },
    { name: '工作流控制', max: 10 },
    { name: '工具生态', max: 10 },
    { name: '可观测性', max: 10 },
    { name: '安全/沙箱', max: 10 },
  ];

  chart.setOption({
    tooltip: {
      trigger: 'item',
      appendToBody: true,
    },
    legend: {
      data: ['Agent OS', '行业标杆均值'],
      bottom: 10,
      textStyle: { color: muted, fontSize: 13 },
      itemWidth: 16,
      itemHeight: 10,
    },
    radar: {
      indicator: indicators,
      shape: 'polygon',
      radius: '65%',
      nameGap: 8,
      name: {
        textStyle: { color: ink, fontSize: 12, fontWeight: 600 },
      },
      splitArea: {
        areaStyle: {
          color: ['rgba(59,130,246,0.02)', 'rgba(59,130,246,0.04)', 'rgba(59,130,246,0.06)', 'rgba(59,130,246,0.08)', 'rgba(59,130,246,0.10)']
        }
      },
      splitLine: {
        lineStyle: { color: rule, width: 1 }
      },
      axisLine: {
        lineStyle: { color: rule, width: 1 }
      },
    },
    series: [{
      type: 'radar',
      animation: false,
      data: [
        {
          value: [9, 8, 9, 8, 7, 1, 4, 2, 3, 4],
          name: 'Agent OS',
          symbol: 'circle',
          symbolSize: 6,
          lineStyle: { color: accent, width: 2 },
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: 'rgba(59,130,246,0.35)' },
              { offset: 1, color: 'rgba(59,130,246,0.05)' }
            ])
          },
          itemStyle: { color: accent }
        },
        {
          value: [2, 4, 1, 2, 7, 8, 8, 9, 8, 7],
          name: '行业标杆均值',
          symbol: 'diamond',
          symbolSize: 6,
          lineStyle: { color: accent2, width: 2, type: 'dashed' },
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: 'rgba(139,92,246,0.15)' },
              { offset: 1, color: 'rgba(139,92,246,0.02)' }
            ])
          },
          itemStyle: { color: accent2 }
        }
      ]
    }]
  });

  window.addEventListener('resize', function() { chart.resize(); });
})();
