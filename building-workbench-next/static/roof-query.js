// Both entry points parse the same limited vocabulary locally. Only structured filters leave the page.
const RoofQuery = (() => {
  const fail = message => { throw new Error(message); };
  const key = s => s.normalize('NFKC').toLocaleLowerCase().replace(/\s+/g,'');
  const two = value => String(value).padStart(2,'0');

  function target(question) {
    // Find identifiers before removing spaces. A following date is not part of S_123.
    const raw = question.normalize('NFKC').toLowerCase();
    const text = key(raw);
    if (!/屋面|屋顶/.test(text) || !/温|热|峰/.test(text) ||
        /提交|重算|删除|导入|预算|能耗|负荷|用电|舒适度|相位|操作温度|墙面|外墙|湿度|太阳|室外气温|室外空气|露点|热通量累计|全楼|全部屋面|所有屋面|多个房间|整栋|所有房间/.test(text))
      fail('请只问一个屋面指标和相邻房间的空气温度。查其他量请打开已有数据目录。');
    if (/\br\d+-\d+|r\d+-\d+/.test(text)) fail('请按屋面编号查相邻热区，并核对返回的房间编号。不能直接指定另一间房。');
    const ids = [...new Set(raw.match(/s_\d+/g) || [])];
    if (ids.length > 1 || /s_(?!\d)|s_\d+[a-z_]|s_\d+[-/]\d|s[-]?\d/i.test(raw) ||
        /(?:屋面|屋顶)(?:编号)?\d+(?![-/月\d])/.test(text) || /(?:屋面|屋顶)编号/.test(text)&&!ids.length)
      fail('请明确一个屋面编号，例如 S_123。留空可先列出实际屋面。');
    if (/外(?:表面|侧|层|部|界面)(?:的)?(?:表面)?(?:的)?(?:导热|热通量|热流)|对流|辐射|热通量|热流总量|热流率|最低|最冷|低谷|谷值|波谷|平均温差/.test(text))
      fail('请核对指标。这里比较每天的最高值，可查外表面温度、内表面温度或内表面导热流密度。');
    const measures = [
      ['outside', /外表面(?!导热|热流)|屋面外温|屋顶外温|外侧(?:的)?(?:表面)?温度/],
      ['inside', /内表面(?!导热|热流)|屋面内温|屋顶内温|内侧(?:的)?(?:表面)?温度/],
      ['inward', /导热|热流/]
    ].filter(([,pattern])=>pattern.test(text));
    if (measures.length > 1 || /外表面(?:导热|热流)|内外表面|外内表面|对流|辐射/.test(text))
      fail('每次核对一项屋面指标。可查外表面温度、内表面温度或内表面导热流密度。');
    if (/\d{1,2}:\d{2}|(?:\d|[一二三四五六七八九十两])(?:点|时(?!间))|凌晨|清晨|上午|中午|下午|傍晚|夜间|白天/.test(text)) fail('查单个时刻请用已有数据目录。此处比较每天的峰值区间。');
    return {focus:measures[0]?.[0] || 'outside', surface:ids[0]?.toUpperCase() || ''};
  }

  function dates(text) {
    if (/春季|冬季|秋季|全年|整年|季度|周末|工作日|跨年|(?:19|20)\d\d年/.test(text))
      fail('请在日期栏明确选择原算例中的范围。');
    const md = (m,d) => {
      const date = new Date(Date.UTC(2025,+m-1,+d));
      if (date.getUTCMonth()+1!==+m || date.getUTCDate()!==+d) fail('请核对月日。');
      return two(m)+'-'+two(d);
    };
    const span = text.match(/(\d{1,2})(?:月|-|\/)(\d{1,2})(?:日|号)?(?:到|至|–|—|~|-)(?:(\d{1,2})(?:月|-|\/))?(\d{1,2})(?:日|号)?/);
    const single=text.match(/(\d{1,2})(?:月|-|\/)(\d{1,2})(?:日|号)?/);
    const other=text.replace(span?.[0] || single?.[0] || '', '');
    if (/\d月|\d{1,2}[-/]\d{1,2}|(?:[一二四五六七八九十0-24-9]|\d\d+)[天日]/.test(other) ||
        /[一二三四五六七八九十]月/.test(other)) fail('请用月日明确时段，例如 7月19日到21日。');
    if (span || single) {
      const [,m,d]=span || single, start=md(m,d);
      let end=span?md(span[3]||m,span[4]):start;
      if (/(?:三|3)[天日]/.test(other)) {
        const last=new Date(Date.UTC(2025,+m-1,Number(d)+2));
        const third=md(last.getUTCMonth()+1,last.getUTCDate());
        if (last.getUTCFullYear()!==2025 || (span && end!==third) ||
            (!span && !/(?:日起|号起|日起算|号开始|日开始|连续|起)(?:连续)?(?:3|三)[天日]/.test(text)))
          fail('请写明三天的起止月日，避免误选日期。');
        end=third;
      }
      if (start>end) fail('请提供同一模拟年内，按时间先后排列的起止月日。');
      return {start,end};
    }
    if (/夏季|夏天/.test(text) && !/(?:三|3)[天日]/.test(text))
      fail('夏季的哪几天？请写夏季三天或指定起止月日。');
    return /(?:三|3)[天日]/.test(text) ? {days:'3', ...(/夏季|夏天/.test(text)?{season:'summer'}:{})} : {};
  }

  function frequency(text) {
    const numbers=['零','一','二','三','四','五','六','七','八','九'];
    text=text.replace(/每(?:隔)?半小时/g,'每30分钟').replace(/每(?:隔)?分钟/g,'每1分钟')
      .replace(/两分钟/g,'二分钟').replace(/每(?:隔)?(\d+)分(?!钟)/g,'每$1分钟');
    text=text.replace(/([一二三四五六七八九]?)(十?)([一二三四五六七八九]?)分钟/g, (v,a,t,b)=>{
      if ((!a && !t && !b) || (!t && a && b)) return v;
      const minute=t?10*(a?numbers.indexOf(a):1)+(b?numbers.indexOf(b):0):numbers.indexOf(a||b);
      return minute+'分钟';
    });
    text=text.replace(/(?:每)?(?:\d+分钟|小时)(?:求解|计算)/g,'')
      .replace(/(?:求解|计算)步长(?:为)?\d+分钟/g,'');
    if (/(?:不需要|不要|不看|不用|排除|不查)(?:逐|每|\d)/.test(text))
      fail('请直接说明所需的频率，例如只看逐时。');
    const values=[...text
      .matchAll(/(\d+)(?:分钟|min(?:utes?)?)/g)].map(m=>Number(m[1]));
    const hourly=/逐时|每(?:隔)?(?:1|一)?小时|逐小时|按小时|小时平均|小时均值|小时(?:值|记录|数据|间隔|频率|级|保存)/.test(text);
    const stepped=/逐步|每步|按求解步长/.test(text);
    if (/逐[日天](?:保存|记录|均值)|[日天]平均|每月|逐月|每秒|逐秒|秒钟|半小时|(?:\d\d+|[02-9]|[两二三四五六七八九十])小时|\d+\.\d+(?:分|min)|[零一两二三四五六七八九十]分钟|每(?:隔)?[一两二三四五六七八九十\d]+(?:分(?!钟)|刻|秒|时)|\d+秒/.test(text)
        || new Set(values).size>1 || values.some(m=>m<1 || m>60 || (hourly && m!==60) || (stepped && m===60))
        || (hourly && stepped)) fail('请选择一种保存频率。日内峰值需逐步或逐时区间。');
    if (values.length) return {frequency:values[0]===60?'Hourly':'Timestep',minutes:String(values[0])};
    return {frequency:hourly?'Hourly':stepped?'Timestep':'auto'};
  }

  function interpret(question, sites) {
    const targetInfo=target(question);
    const text=key(question.normalize('NFKC').replace(/s_\d+/ig,' '));
    const names=new Set(sites.flatMap(site=>site.split(/\s*·\s*/)).filter(n=>n.length>=2 &&
      !/^(共享气象|CSWD|IWEC|EPW|TMY\d?)$/i.test(n) && text.includes(key(n))));
    const hits=[...names].filter(name=>![...names].some(longer=>name!==longer && key(longer).includes(key(name))));
    if (hits.length!==1) fail(hits.length?'出现多个地点，请只选一个地点。':'没能从本机结果识别地点。请写已登记的地点，或在下方按条件查询。');
    return {city:hits[0],...targetInfo,...dates(text),...frequency(text)};
  }
  return {target,interpret,frequency:q=>frequency(key(q))};
})();
