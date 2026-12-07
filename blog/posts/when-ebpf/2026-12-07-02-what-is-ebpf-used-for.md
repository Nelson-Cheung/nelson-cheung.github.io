---
title: 学术界和工业界到底在用 eBPF 做什么？
date: 2026-12-07
---

上一篇我们把学术界对 eBPF 的批评分析了一遍，结论看起来相当悲观，但紧接着一个绕不开的问题就来了。既然 eBPF 有这么多问题，过去七年里发表在各大顶会上的近百篇应用论文，究竟在用 eBPF 做什么事情？

如果我们剥掉“基于 eBPF 实现”这层外壳，把这些工作放回到 **内核扩展（Kernel Extension）** 这个更大的视角里审视，就会看清三个更本质的问题。第一，在 Linux 内核里，这些工作到底是怎么使用 eBPF 的，用到了什么现有机制，又往内核里新增了哪些新的扩展机制？第二，从系统目标来看，它们真正想在内核里引入什么功能、解决什么瓶颈，如果是 Kernel Offload 到底卸载了多少比例？第三，跳出具体工具来看，从内核扩展的演进视角出发，eBPF 真正为 Linux 新增了什么可扩展能力，又把哪些本可解耦的设计强行绑在了一起，最终在实践中沉淀出了哪几种典型范式？

---

## 一、讨论边界划分

把讨论聚焦到 **Linux 通用内核扩展**之前，先简单排除专门服务于 eBPF 自身的生态工作。

- **与专用硬件强绑定的工作**。这类工作要么把 eBPF 当作硬件执行器或电路综合 IR，要么运行在可编程交换机、无 MMU 嵌入式芯片或专用安全硬件上，脱离了通用操作系统内核扩展的讨论范围。
  - FPGA、SmartNIC 与计算存储卸载，包括 [hXDP[osdi20]](https://www.usenix.org/conference/osdi20/presentation/brunella)、[Program Warping[atc22]](https://www.usenix.org/conference/atc22/presentation/bonola)、[eHDL[asplos23]](https://dl.acm.org/doi/10.1145/3582016.3582035)、[λ-IO[fast23]](https://www.usenix.org/conference/fast23/presentation/yang-zhe)。
  - 可编程交换机端网协同，包括 [TCP's Third Eye[ebpf23]](https://doi.org/10.1145/3609021.3609295)、[P4Control[sp24]](https://ieeexplore.ieee.org/abstract/document/10646823/)。
  - 无 MMU 微控制器与嵌入式固件，包括 [RapidPatch[sec22]](https://www.usenix.org/conference/usenixsecurity22/presentation/he-yi)、[Femto-Containers[middleware22]](https://dl.acm.org/doi/10.1145/3528535.3565242)、[BlueSWAT[ccs24]](https://doi.org/10.1145/3658644.3670397)、[μBPF[ebpf24]](https://doi.org/10.1145/3672197.3673433)。
  - 专用安全硬件飞地与隔间，包括 [RAKIS[eurosys25]](https://dl.acm.org/doi/10.1145/3689031.3696090)（Intel SGX）、[Deprivileging GPU Drivers[ccs25]](https://dl.acm.org/doi/abs/10.1145/3719027.3765036)（CHERI）。
- **专门为 eBPF 自身服务的工作（单独拆出）**。它们不提供具体业务功能，而是解决 eBPF 大规模运维编排、多租户隔离、探针开销或过审门槛等自身问题（其中 Meta 编排经验会在后文作为生产参照）。
  - 生产编排与治理，包括 [NetEdit[sigcomm24]](https://doi.org/10.1145/3651890.3672227)、[BPFFoundary[atc26]](https://doi.org/10.1145/3828523.3857069)。
  - 多租户虚拟化与语义隔离，包括 [vBPF[osdi26]](https://www.usenix.org/conference/osdi26/presentation/zhang-jing)、[KRAKENGUARD[nsdi26]](https://www.usenix.org/conference/nsdi26/presentation/patel)。
  - 探针开销与过审辅助，包括 [Untraced Processes[ebpf24]](https://dl.acm.org/doi/10.1145/3672197.3673431)、[Kunai[ebpf26]](https://dl.acm.org/doi/10.1145/3837779.3838166)。
- **脱离内核的** `uBPF` **用户态与跨边界路线（单独标注）**。直接把 eBPF 当作用户态或 Hypervisor 侧轻量插件沙箱，顺带说明很多扩展场景其实不需要进 Linux 内核，包括 [Pluginizing QUIC[sigcomm19]](https://dl.acm.org/doi/10.1145/3341302.3342078)、[xBGP[nsdi23]](https://www.usenix.org/conference/nsdi23/presentation/wirtgen)、[5G vRAN[mobicom23]](https://dl.acm.org/doi/pdf/10.1145/3570361.3592493)、[RosenBridge[fast26]](https://www.usenix.org/conference/fast26/presentation/qiu)、[bpftime[osdi25]](https://www.usenix.org/conference/osdi25/presentation/zheng-yusheng)。

---

## 二、现有工作是怎么“使用”eBPF 的？

我们现在讨论 **Linux 通用内核里的真实业务与应用工作**。如果按**现有扩展机制是否够用、Verifier 有没有被修改、内核源码有没有被改动**来分，这些工作呈现出三种非常清晰的工程范式。

### 范式 1，复用现有机制并绕过限制

Linux 上游已经提供了现成的 Hook（如 `XDP`、`tc`、`sockmap`、`kprobe`、`uprobe`、`fentry`、`cgroup-bpf`、`sched_ext`）和 Map/Ringbuf。范式1不改内核，直接基于现成机制做系统，但只要逻辑稍微复杂，就会立刻遇到 Verifier 和 ISA 的设计瓶颈，因此被迫做各种绕过与功能妥协。

- **拆分程序、砍功能与冷热切分**。[BMC[nsdi21]](https://www.usenix.org/conference/nsdi21/presentation/ghigoff) 用 XDP 加速 Memcached，却只能卸载 UDP `GET` 且限制 Value 不超过 1000B，还要拆成 3 次以上尾调用。[Electrode[nsdi23]](https://www.usenix.org/conference/nsdi23/presentation/zhou) 用 `tc` 和 XDP 加速 Multi-Paxos，却明确放弃在内核做丢包重传和 View Change。[DINT[nsdi24]](https://www.usenix.org/conference/nsdi24/presentation/zhou-yang) 在内核加速分布式事务，被迫用定长 Map 模拟锁表，并把复杂冲突留在用户态。[BPF-DB[sigmod25]](https://dl.acm.org/doi/10.1145/3725272) 在受限字节码里硬搓嵌入式事务数据库，开篇第一句就坦言深受 Verifier 复杂度限制。
- **围绕受限并发原语重构算法或降维策略**。[State-Compute Replication[nsdi25]](https://www.usenix.org/conference/nsdi25/presentation/xu-qiongwen) 在 XDP 上并行化单流有状态处理，必须专门绕开单程序只能持一把 `bpf_spin_lock` 的限制。[Sifter[mobicom22]](https://dl.acm.org/doi/pdf/10.1145/3495243.3560548) 做 Android 驱动安全过滤同样撞上 Verifier 编程约束。[eMicro[ccs26]](https://dl.acm.org/doi/10.1145/3830454.3832688) 把微服务多跳访问控制策略编译成 DFA 状态机，[Copper and Wire[asplos25]](https://dl.acm.org/doi/10.1145/3669940.3707257) 用 `cgroup-bpf` 传递上下文并执行服务网格策略。
- **轻量应用**。只有当内核逻辑本身极短小、只读或高度贴合上游新框架时，这一范式才真正顺畅，比如零侵入追踪 [DeepFlow[sigcomm23]](https://dl.acm.org/doi/10.1145/3603269.3604823)、热调内核参数 [Xkernel[osdi26]](https://www.usenix.org/conference/osdi26/presentation/chen-zhongjie)、感知锁抢占动态自旋 [FlexGuard[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764852)，以及直接基于上游 `sched_ext` 的 [Aeolia[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764816)、[Tamias[sosp26]](https://dl.acm.org/doi/10.1145/3830418.3843891) 和 [Kernel Concurrency Fuzzing[sec26]](https://www.usenix.org/conference/usenixsecurity26/presentation/xu-jiacheng)。

### 范式 2，复用现有机制但修改 Verifier

当现成 Hook 已经够用、但 Verifier 的静态检查过严或缺少所需约束时，研究者选择不换eBPF编程模型，直接改 Verifier 代码来放行或扩展能力。例如 [saBPF[socc21]](https://dl.acm.org/doi/10.1145/3472883.3486976) 为支持按容器命名空间隔离安全审计直接修改了 Verifier，[RingGuard[ebpf23]](https://dl.acm.org/doi/10.1145/3609021.3609304) 对 Linux `io_uring` 异步 I/O 请求做安全审计与过滤时同样需要改 Verifier 才能通过检查。

### 范式 3，修改内核新增子系统扩展机制

近五年 OSDI、SOSP、NSDI 和 ATC 上最值得关注的趋势。原版 Linux 和 eBPF 根本没有对应的触发点、状态结构或操作原语，论文真正的核心贡献其实是**修改内核源码，把内核子系统改造成可插拔的新扩展框架，再把策略入口接上 eBPF**（不少还顺带改了 Verifier，并把 eBPF 写不动的锁和数据结构封进内核 C `kfunc`）。

- **存储与文件系统扩展机制**。[ExtFUSE[atc19]](https://www.usenix.org/conference/atc19/presentation/bijlani) 改造 FUSE 内核模块新增快路径扩展点。[XRP[osdi22]](https://www.usenix.org/conference/osdi22/presentation/zhong) 修改约 900 行 Linux 内核代码，在 NVMe 中断路径引入近数据存储重提交机制，同时新增 ext4 元数据摘要缓存并扩展 Verifier 动态缓冲区检查。[RESYSTANCE[icde26]](https://doi.org/10.1109/icde65706.2026.00231) 为了把 LSM-tree 归并压缩搬进内核，在 `io_uring` 上新增专用 BPF Hook 并直接修改了 Verifier。
- **内存管理、页缓存与缺页扩展机制**。[FetchBPF[atc24]](https://www.usenix.org/conference/atc24/presentation/cao) 新增内存预取 Hook 与 Helper，[PageFlex[atc25]](https://www.usenix.org/conference/atc25/presentation/yelam) 新增可写 Tracepoints 支撑换页策略委托，[bpf_fault[sosp26]](https://dl.acm.org/doi/10.1145/3830418.3843896) 在缺页异常路径上引入自定义扩展触发点。最典型的是 [cache_ext[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764820)，改造页缓存子系统暴露 `struct_ops` 策略插槽，但由于 eBPF 锁与数据结构受限，被迫把核心淘汰链表和锁全部封装在内核 C `kfunc` 里，还额外维护占 0.4%–1.2% 内存的合法 Folio 哈希表来防伪造指针。
- **调度、同步、电源与网络传输扩展机制**。[ghOSt[sosp21]](https://dl.acm.org/doi/10.1145/3477132.3483542) 新增可委托调度类，[SynCord[osdi22]](https://www.usenix.org/conference/osdi22/presentation/park) 改造内核锁原语暴露排队策略 API，[The Ties that un-Bind[sigcomm21]](https://dl.acm.org/doi/10.1145/3452296.3472922) 上游化 `sk_lookup` 套接字解耦机制，[eBPF Governors[ics26]](https://dl.acm.org/doi/full/10.1145/3797905.3800518) 新增 CPU 调频策略接口。网络传输侧的 [eTran[nsdi25]](https://www.usenix.org/conference/nsdi25/presentation/chen-zhongjie) 因为原生 XDP 缺发包拦截、缺主动造包、缺流量整形，直接向内核新增 `XDP_EGRESS`、`XDP_GEN` 和 `BPF_MAP_TYPE_PKT_QUEUE`。[XDP_CLONE[ebpf26]](https://dl.acm.org/doi/10.1145/3837779.3838159) 和 [Netkit[ebpf26]](https://dl.acm.org/doi/10.1145/3837779.3838164) 则分别在驱动层补齐包复制原语和新增容器虚拟网卡驱动。
- **安全子系统、分配器与虚拟化扩展机制**。[LBM[sp19]](https://ieeexplore.ieee.org/document/8835285) 在外设协议栈新增过滤 Hook，[SeaK[sec24]](https://www.usenix.org/conference/usenixsecurity24/presentation/wang-zicheng)、[BUDAlloc[sec24]](https://www.usenix.org/conference/usenixsecurity24/presentation/ahn) 和 [SwiftSweeper[sp25]](https://ieeexplore.ieee.org/document/11023465/) 均修改内核分配器或页错误处理路径来暴露自定义扩展点，[HyperTurtle[atc25]](https://www.usenix.org/conference/atc25/presentation/zur) 改造 KVM 接口并重构逻辑以适应 eBPF 限制，把嵌套虚拟化处理下沉到宿主机。

---

## 三、用到了哪些机制，又缺什么机制？

拆完这三种范式，就能清楚看到“eBPF 真正提供的扩展能力”与“复杂系统实际需求”之间的错位。

**现有 Linux 内核工作真正重度依赖的 eBPF 机制，核心是四块。**

1. **事件驱动的精细 Hook 触发机制**。很多工作选 eBPF，第一原因其实不是安全，而是这套现成、细粒度的事件触发点。比如 `kprobe`/`uprobe`/`fentry` 能在任意函数出入口无侵入埋点，`XDP`/`tc`/`sk_msg`/`sk_lookup` 能在包刚进驱动或套接字时抢先拦截，`sched_ext`/`struct_ops` 直接把回调钉在子系统核心决策点上。
2. **原地执行 + 跨态共享通信原语（Maps、Ring Buffer、**`AF_XDP`**）**。在事件触发点原地完成过滤、聚合或快路径处理，能避免把高频原始事件甩到用户态。[cache_ext[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764820) 给出了一个非常硬核的数据，**即使只通过 BPF Ring Buffer 把 Page Cache 事件传递到用户态、什么策略计算都不做，部分 RocksDB 负载的性能就已经下降了 16.6%–20.6%**。这恰恰解释了为什么很多系统宁可忍受 eBPF 的别扭，也要尽量在内核事件点原地干活。
3. **现成的内核动作原语（Helper /** `kfunc`**）**。例如 [Electrode[nsdi23]](https://www.usenix.org/conference/nsdi23/presentation/zhou) 依赖 `bpf_clone_redirect` 做一对多广播，[SPRIGHT[sigcomm22]](https://doi.org/10.1145/3544216.3544259) 和 [Tigger[vldb23]](https://vldb.org/pvldb/vol16/p3335-butrovich.pdf) 依赖 `sockmap`/`sk_msg` 做套接字间重定向和共享内存唤醒，[cache_ext[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764820) 依赖 `kfunc` 操作页缓存链表。
4. **加载期静态兜底与在线热替换**。免重启挂载、秒级回滚以及 `sched_ext` 看门狗超时自动回退默认调度器，构成了线上动态加载的底线保障。

**但只要业务越过“只读观测”和“简单包转发”，系统真正需要、原生 eBPF 却缺位的机制立刻暴露。**

- **传输与转发原语残缺**，缺发包拦截、缺内核造包、缺包复制、缺流量整形缓冲，逼出了 [eTran[nsdi25]](https://www.usenix.org/conference/nsdi25/presentation/chen-zhongjie) 和 [XDP_CLONE[ebpf26]](https://dl.acm.org/doi/10.1145/3837779.3838159) 的内核改造。
- **跨子系统上下文割裂**，存储中断和网络发送的 Hook 互相不通，[ChainIO[ebpf25]](https://doi.org/10.1145/3748355.3748371) 想直接打通磁盘 I/O 与网络发送便卡在跨层所有权验证上。
- **状态管理与并发原语残缺**，缺自定义数据结构、动态堆、多锁并发和可抢占执行，逼得 [cache_ext[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764820) 把链表退回内核 C `kfunc`，让 [BPF-DB[sigmod25]](https://dl.acm.org/doi/10.1145/3725272) 和 [State-Compute Replication[nsdi25]](https://www.usenix.org/conference/nsdi25/presentation/xu-qiongwen) 极其拧巴。
- **硬件算力指令缺失**，缺浮点、SIMD 和硬件加密，逼得 [ghOSt[sosp21]](https://dl.acm.org/doi/10.1145/3477132.3483542) 退回用户态、[cache_ext[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764820) 用定点数近似 LHD 概率密度，并拖累要在 eBPF 内算密码学 MAC 的 [Sealing the Window[sp26]](https://ieeexplore.ieee.org/abstract/document/11573416) 和做键值归并排序的 [RESYSTANCE[icde26]](https://doi.org/10.1109/icde65706.2026.00231)。

---

## 四、剥开 eBPF，它们在内核做什么？

看系统论文最容易把手段当成目的。其实绝大多数工作的真正意图都是**在内核中引入某项功能、解决某个系统瓶颈，eBPF 只是落地这项功能的一种技术手段**。聚焦 Linux 内核主战场，这些工作主要在做四件事。

### 4.1 可观测性

- 微服务多语言多跳、数据库和 LLM 推理横跨用户态与内核多层栈，内核深处还有大量无法通过 `sysctl` 调节的硬编码性能常量。线上排查既不能改业务源码重编、不能重启机器，更绝不允许在线加载有宕机风险的不可控扩展代码。
- 在关键路径无侵入插入只读探针，并在内核原地过滤聚合，解决“把全量原始事件拷到用户态压垮 CPU 和带宽”的观测瓶颈。典型工作包括零代码追踪 [DeepFlow[sigcomm23]](https://dl.acm.org/doi/10.1145/3603269.3604823)、数据库诊断 [Tastes Great[sigmod22]](https://dl.acm.org/doi/10.1145/3514221.3517845) 与 [DBdoctor[icde26]](https://doi.org/10.1109/icde65706.2026.00280)、网络栈延迟遥测 [Waiting at the front door[imc26]](https://dl.acm.org/doi/10.1145/3777912.3809152) 与 [Wireless ISP Latency[imc24]](https://dl.acm.org/doi/10.1145/3646547.3688438)、大模型推理追踪 [eInfer[ebpf25]](https://doi.org/10.1145/3748355.3748372)、Android 进程剖析 [Interactive Mobile Systems[mobicom24]](https://doi.org/10.1145/3636534.3649357)，以及热调内核常量的 [Xkernel[osdi26]](https://www.usenix.org/conference/osdi26/presentation/chen-zhongjie)。
- **Kernel 占比**极薄，只做只读采集与轻量统计聚合，复杂分析、存储和可视化全在用户态。

### 4.2 内核卸载（Kernel Offload）

- **为了**解决**频繁跨态切换（syscall 与上下文切换）、冗长内核路径（TCP/IP 协议栈、VFS、FUSE、Sidecar）以及多次内存拷贝**带来的延迟和 CPU 瓶颈。本质是把热点快路径前移到离驱动最近的位置。
- 把现有 Kernel Offload 论文拆开看，会发现三个非常清晰的分类。
  - **极薄热点快路径卸载（Kernel 占核心逻辑的 10%–30%）**。只把高频、无复杂状态的快路径塞进内核，复杂状态机、写路径、异常处理全留用户态。
    - [BMC[nsdi21]](https://www.usenix.org/conference/nsdi21/presentation/ghigoff) 只卸 Memcached 的 UDP `GET` 读缓存命中，TCP `SET` 和大对象全部回退用户态。
    - [Electrode[nsdi23]](https://www.usenix.org/conference/nsdi23/presentation/zhou) 只卸 Multi-Paxos 正常路径的一对多克隆广播、Follower 快回复 ACK 和 Leader 攒 Quorum，重传、View Change 和状态机执行全留用户态。
    - [DINT[nsdi24]](https://www.usenix.org/conference/nsdi24/presentation/zhou-yang) 只卸 2PC/OCC 锁获取、版本校验与提交快路径，冲突回滚留在用户态。
    - [ExtFUSE[atc19]](https://www.usenix.org/conference/atc19/presentation/bijlani) 和 [XRP[osdi22]](https://www.usenix.org/conference/osdi22/presentation/zhong) 只在内核处理简单元数据命中或 NVMe 中断中固定布局的 B+ 树只读/原地更新跳转，复杂并发写和崩溃一致性仍在用户态或完整文件系统层。
    - [Tigger[vldb23]](https://vldb.org/pvldb/vol16/p3335-butrovich.pdf) 和 [SPRIGHT[sigcomm22]](https://doi.org/10.1145/3544216.3544259) 只做连接池转发或共享内存描述符唤醒，业务逻辑和复杂协议解析（SQL 路由、TLS）全在用户态。
  - **重度或全量逻辑卸载（Kernel 占 70%–100%）**。一旦试图把完整有状态系统、传输协议栈、大块内存归并或密码学计算塞进内核 eBPF，就会全面撞上第一篇提到的 Verifier、Map 和 ISA 死穴。包括 [BPF-DB[sigmod25]](https://dl.acm.org/doi/10.1145/3725272)（嵌入式 ACID 数据库）、[RESYSTANCE[icde26]](https://doi.org/10.1109/icde65706.2026.00231)（LSM Compaction 归并排序，被迫改内核 + 改 Verifier）、[eTran[nsdi25]](https://www.usenix.org/conference/nsdi25/presentation/chen-zhongjie)（TCP/Homa 传输层，被迫大改内核且仍留 root 控制面处理复杂连接管理）、[Tamper-Evident Logging[ccs25]](https://dl.acm.org/doi/10.1145/3719027.3765024) 与 [Sealing the Window[sp26]](https://ieeexplore.ieee.org/abstract/document/11573416)（纯标量算密码学 MAC），以及常驻内核的 [SeaK[sec24]](https://www.usenix.org/conference/usenixsecurity24/presentation/wang-zicheng)、[BUDAlloc[sec24]](https://www.usenix.org/conference/usenixsecurity24/presentation/ahn)、[SwiftSweeper[sp25]](https://ieeexplore.ieee.org/document/11023465/) 和 [ONCache[nsdi25]](https://www.usenix.org/conference/nsdi25/presentation/lin-shengkai)。
  - **主动退回用户态（Kernel 占不到 5%，95% 在用户态）**。[Revisiting OVS[sigcomm21]](https://doi.org/10.1145/3452296.3472914) 和 [Tux[vldb26]](https://dl.acm.org/doi/10.14778/3778092.3778096) 只在内核留极薄的 `AF_XDP` 分流，把 95% 以上的重数据面逻辑放回用户态原生代码。

### 4.3 内核子系统策略引擎（Policy Engine）

- 通用 OS 的一刀切默认策略（CFS 调度、LRU 页缓存、默认预取换页、固定锁排队）在异构混部工作负载下严重次优。本质目的是在内核里做**机制与策略分离**，把决策点抽象成一个可插拔的 Policy Engine，让不同应用或 `cgroup` 按负载特征定制策略。
- **做了什么与 Kernel 占比**。底层数据结构和并发机制依然用内核 C 代码改内核实现，eBPF 只写几十到几百行的打分/决策胶水（如 [cache_ext[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764820)、[Syrup[sosp21]](https://dl.acm.org/doi/10.1145/3477132.3483548)、[SynCord[osdi22]](https://www.usenix.org/conference/osdi22/presentation/park)、[FetchBPF[atc24]](https://www.usenix.org/conference/atc24/presentation/cao)、[bpf_fault[sosp26]](https://dl.acm.org/doi/10.1145/3830418.3843896)、[The Ties that un-Bind[sigcomm21]](https://dl.acm.org/doi/10.1145/3452296.3472922)，以及直接用主线 `sched_ext` 的 [Aeolia[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764816) 与 [Tamias[sosp26]](https://dl.acm.org/doi/10.1145/3830418.3843891)）。一旦策略算法太复杂，[ghOSt[sosp21]](https://dl.acm.org/doi/10.1145/3477132.3483542) 和 [PageFlex[atc25]](https://www.usenix.org/conference/atc25/presentation/yelam) 则把策略计算主体放回用户态。

### 4.4 高频动态规则

- 解决用户态代理（Sidecar、iptables、用户态审计）转发损耗高，同时策略规则又随容器生命周期和安全态势高频变动的矛盾。典型工作把高层声明式规则实时编译成短小有界字节码注入内核，如服务网格 [Copper and Wire[asplos25]](https://dl.acm.org/doi/10.1145/3669940.3707257)、多跳访问控制 [eMicro[ccs26]](https://dl.acm.org/doi/10.1145/3830454.3832688)、百万端点广域网流量工程 [MegaTE[sigcomm24]](https://dl.acm.org/doi/10.1145/3651890.3672242)、外设协议过滤 [LBM[sp19]](https://ieeexplore.ieee.org/document/8835285)、Android 系统调用沙箱 [Sifter[mobicom22]](https://dl.acm.org/doi/pdf/10.1145/3495243.3560548)、容器审计 [saBPF[socc21]](https://dl.acm.org/doi/10.1145/3472883.3486976) 和 `io_uring` 防护 [RingGuard[ebpf23]](https://dl.acm.org/doi/10.1145/3609021.3609304)。

---

## 五、从内核扩展看 eBPF 的新增与错位

如果把视野拉高到整个操作系统**内核扩展（Kernel Extensibility）**的演进脉络，而不是狭隘地纠结某工具和技术的孰优孰劣，很多令人困惑的现象会一下子豁然开朗。任何一套内核扩展体系，其实都在回答两个彼此独立的问题，第一是**“内核向外部暴露了哪些可扩展接口与挂载机制（Extensibility Surface）”**，第二是**“扩展代码以什么语言、运行模型和安全机制进入内核（Execution & Safety Model）”**。

### 5.1 eBPF 新增的核心内核扩展机制

平心而论，过去十年 Linux 社区围绕 eBPF 沉淀出的最大遗产，并不是受限字节码本身，而是**一整套前所未有的、标准化的内核可扩展接口层**。

1. **极靠前的标准化事件触发点**。在驱动收包尚未分配 `sk_buff` 之前拦截数据包的 **XDP**、套接字层直接重定向的 `sockmap`**/**`sk_msg`、解耦 IP 与套接字绑定的 `sk_lookup`、纳秒级低开销内核函数挂钩 `fentry`**/**`fexit` **Trampoline**，以及按容器粒度生效的 `cgroup-bpf`。这些触发点比传统内核挂载点位置更靠前、粒度更细、协议栈路径更短。
2. **核心子系统的可插拔策略插槽（**`struct_ops` **与** `sched_ext`**）**。原本硬编码在内核里的调度器、TCP 拥塞控制，以及近几年论文不断往外推的页缓存、缺页处理、预取、锁排队和存储中断重提交，都在沿着“内核维护稳定机制与数据结构、外部以回调注入策略”的模式重构。配合 `sched_ext` 这类看门狗超时自动回退机制，操作系统第一次把最核心的决策路径规模化地做成了可热插拔接口。
3. **面向大规模生产治理的动态生命周期机制**。免重启加载、秒级热替换与回滚，以及跨内核版本的 BTF/CO-RE 重定位。正如刚才单独拆出的 [NetEdit[sigcomm24]](https://doi.org/10.1145/3651890.3672227) 和 [BPFFoundary[atc26]](https://doi.org/10.1145/3828523.3857069) 所揭示的，Meta 单台生产机可以并发编排 50–150 个由不同服务团队独立灰度的微型扩展函数，这种高密度动态治理能力是传统粗粒度内核扩展形态难以支撑的。

### 5.2 根本矛盾，扩展接口与字节码的强绑定

看清这两层之后，过去七年 eBPF 生态里所有的别扭之处，其实都源于同一个架构错位，**Linux 把最新一代最值钱的“内核可扩展接口（Hook、策略插槽、热替换）”，独家绑定在了“受限字节码 + 静态 Verifier”这一种执行与安全模型上**。

- **范式 1 的无奈**。大量论文真正想要的只是 XDP、TC、Tracepoint 或 `sockmap` 这些**高性能事件触发点**和免改内核的部署便利，结果为了拿到触发口，被迫咽下寄存器稀缺、无 SIMD、无动态堆和 40% Verifier 误拒率的全部代价。
- **范式 3 的反讽**。更耐人寻味的是那些自己动手大改 Linux 内核、为存储、内存、传输协议或分配器**造出全新内核扩展机制**的论文（如 [RESYSTANCE[icde26]](https://doi.org/10.1109/icde65706.2026.00231)、[eTran[nsdi25]](https://www.usenix.org/conference/nsdi25/presentation/chen-zhongjie)、[cache_ext[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764820)、[SeaK[sec24]](https://www.usenix.org/conference/usenixsecurity24/presentation/wang-zicheng)、[BUDAlloc[sec24]](https://www.usenix.org/conference/usenixsecurity24/presentation/ahn)、[SwiftSweeper[sp25]](https://ieeexplore.ieee.org/document/11023465/)）。既然已经通过修改内核建立了新的可扩展机制，上层扩展代码的执行与安全模型本不必死绑在静态验证字节码上。但在顶会审稿的“安全默认项”惯性下，大家还是习惯性地把新接口接上 eBPF，结果往往不得不一边放宽 Verifier、一边把核心数据结构和锁塞回内核 C `kfunc`。

### 5.3 Linux 内核扩展的六种典型范式

把第二节的**内核改造方式**（复用现有机制、改 Verifier、改内核造新机制）与第四节的**系统目标与内核占比**交叉合并，过去七年 Linux 通用内核扩展主战场上的工作，其实可以收束为六种非常清晰的实践范式。

1. **在线可观测与热调优范式**。不改内核（范式 1），直接复用 `kprobe`/`uprobe`/`fentry`、Map、Ringbuf 与 CO-RE，在内核侧保持极薄的只读采集、原地聚合或轻量参数调优，把复杂分析与存储留在用户态。
2. **高频动态规则下推范式**。主要复用现成网络/安全 Hook（范式 1，少数通过范式 2 改造 Verifier），由上层控制面将安全或流量策略动态编译为短小有界规则引擎（DFA、ACL、流表打标与上下文传递）热注入内核。
3. **热点快路径局部卸载范式（冷热切分）**。不改内核（范式 1），借助 `XDP`、`tc`、`sockmap`/`sk_msg` 等贴近驱动或套接字的现成触发点，只将约 10%–30% 的高频无复杂状态快路径（读命中、正常路径广播与转发）前移至内核，围绕 Verifier 约束做拆尾调用与功能裁剪，把写路径、慢路径与异常处理留在用户态。
4. **子系统机制-策略分离范式（策略引擎）**。通常修改内核源码（范式 3，或直接依托已上游化的 `sched_ext`）为存储、内存、调度、锁或虚拟化子系统新增 `struct_ops` 策略插槽与 `kfunc`，由内核 C 代码承载底层数据结构与并发机制，eBPF 侧只写几十到几百行的短小打分/决策胶水。
5. **重度或全量内核逻辑卸载范式**。要么在现有受限模型里硬塞（范式 1），要么大改内核新增传输、存储或分配器 Hook 并常顺带放宽 Verifier（范式 3），试图把 70%–100% 的强状态或重计算核心逻辑（完整 DBMS、传输协议栈、归并排序、密码学 MAC、安全分配器）全部下沉到内核 eBPF 执行。
6. **极薄内核通道 + 用户态旁路范式**。主动收缩内核侧 eBPF 执行逻辑，仅借用 `AF_XDP` 零拷贝分流或极薄事件分发通道（内核占比不到 5%），把 95% 以上的重数据面或复杂策略主体放回用户态原生代码。

---

## 六、小结与预告

把过去七年近百篇工作梳理到这里，eBPF 在学术界和工业界的真实图景已经相当清晰。它的真正价值，是为 Linux 催生了一套标准化的**内核可扩展接口层**；但在实际落地中，由于这套接口与**受限字节码 + 静态 Verifier** 强绑定，各类系统最终分化出了上述六种截然不同的扩展范式。

不过，把“大家都在做什么”以及“用什么范式在做”整理清楚，还只是第一步。紧接着就是整个 **When Do We Really Need eBPF？** 系列最核心的判断问题，**面对这六种内核扩展范式，逐一做一次必要性评估，究竟哪些场景真正离不开 eBPF，哪些场景其实并不需要 eBPF？**

在下一篇里，我们会正面拆解**哪些扩展需求依然高度契合 eBPF（静态验证字节码）**，**哪些场景强绑 eBPF 反而属于本末倒置**；并进一步讨论，把“内核可扩展接口”与“静态字节码验证”解耦之后，那些不需要 eBPF 的场景究竟该走向原生内核模块、用户态旁路，还是以 Safe Rust 编译安全（如 [Bento[fast21]](https://www.usenix.org/conference/fast21/presentation/miller)、[eNetSTL[eurosys25]](https://doi.org/10.1145/3689031.3696094)、[Rex[atc25]](https://www.usenix.org/conference/atc25/presentation/jia)）和轻量 SFI/硬件隔离（如 [KFlex[sosp24]](https://dl.acm.org/doi/10.1145/3694715.3695950)）为代表的新一代安全内核扩展路线。

---

## 七、工作一览表

把第二节的**内核改造方式**（复用现有机制、改 Verifier、改内核造新机制）与第四节的**系统目标与内核占比**交叉合并，过去七年 Linux 通用内核扩展上的工作，其实可以收束为六种非常清晰的实践范式。

| 内核扩展范式 | 对应实现方式 | 依赖或新增的内核扩展机制 | Kernel 占比与角色 | 代表论文 |
| :--- | :--- | :--- | :--- | :--- |
| **在线可观测、诊断与热调优** | 范式 1（复用现有机制） | `kprobe`/`uprobe`/`fentry`、Map、Ringbuf、CO-RE | 极薄，仅做只读采集、原地聚合与轻量调优 | [DeepFlow[sigcomm23]](https://dl.acm.org/doi/10.1145/3603269.3604823)、[Tastes Great[sigmod22]](https://dl.acm.org/doi/10.1145/3514221.3517845)、[DBdoctor[icde26]](https://doi.org/10.1109/icde65706.2026.00280)、[Waiting at the front door[imc26]](https://dl.acm.org/doi/10.1145/3777912.3809152)、[eInfer[ebpf25]](https://doi.org/10.1145/3748355.3748372)、[Xkernel[osdi26]](https://www.usenix.org/conference/osdi26/presentation/chen-zhongjie) |
| **高频动态安全与网络规则下推** | 范式 1 或范式 2（部分改 Verifier） | `tc`、`cgroup-bpf`、`sk_lookup`、`seccomp-ebpf`、外设/LSM Hook | 短小有界规则引擎（DFA、ACL、流表打标与上下文传递） | [The Ties that un-Bind[sigcomm21]](https://dl.acm.org/doi/10.1145/3452296.3472922)、[MegaTE[sigcomm24]](https://dl.acm.org/doi/10.1145/3651890.3672242)、[Copper and Wire[asplos25]](https://dl.acm.org/doi/10.1145/3669940.3707257)、[eMicro[ccs26]](https://dl.acm.org/doi/10.1145/3830454.3832688)、[LBM[sp19]](https://ieeexplore.ieee.org/document/8835285)、[Sifter[mobicom22]](https://dl.acm.org/doi/pdf/10.1145/3495243.3560548)、[saBPF[socc21]](https://dl.acm.org/doi/10.1145/3472883.3486976)、[RingGuard[ebpf23]](https://dl.acm.org/doi/10.1145/3609021.3609304) |
| **热点快路径局部卸载（冷热切分）** | 范式 1（受限于 Verifier 砍功能、拆尾调用） | `XDP`、`tc`、`sockmap`/`sk_msg`、`bpf_clone_redirect` | 约 10%–30%（仅卸读命中、正常路径广播与转发），写路径与异常留用户态 | [BMC[nsdi21]](https://www.usenix.org/conference/nsdi21/presentation/ghigoff)、[Electrode[nsdi23]](https://www.usenix.org/conference/nsdi23/presentation/zhou)、[DINT[nsdi24]](https://www.usenix.org/conference/nsdi24/presentation/zhou-yang)、[Tigger[vldb23]](https://vldb.org/pvldb/vol16/p3335-butrovich.pdf)、[SPRIGHT[sigcomm22]](https://doi.org/10.1145/3544216.3544259)、[ONCache[nsdi25]](https://www.usenix.org/conference/nsdi25/presentation/lin-shengkai)、[eAudit[sp24]](https://ieeexplore.ieee.org/document/10646884/) |
| **子系统机制-策略分离（策略引擎）** | 范式 3（改内核造新扩展插槽）或依托 `sched_ext` | `struct_ops`、`sched_ext`、新增存储/内存/缺页/锁插槽 + `kfunc` | 机制与数据结构在内核 C/`kfunc`，eBPF 写短小打分胶水（复杂策略常回用户态） | [XRP[osdi22]](https://www.usenix.org/conference/osdi22/presentation/zhong)、[ExtFUSE[atc19]](https://www.usenix.org/conference/atc19/presentation/bijlani)、[cache_ext[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764820)、[bpf_fault[sosp26]](https://dl.acm.org/doi/10.1145/3830418.3843896)、[FetchBPF[atc24]](https://www.usenix.org/conference/atc24/presentation/cao)、[PageFlex[atc25]](https://www.usenix.org/conference/atc25/presentation/yelam)、[Syrup[sosp21]](https://dl.acm.org/doi/10.1145/3477132.3483548)、[ghOSt[sosp21]](https://dl.acm.org/doi/10.1145/3477132.3483542)、[SynCord[osdi22]](https://www.usenix.org/conference/osdi22/presentation/park)、[Aeolia[sosp25]](https://dl.acm.org/doi/10.1145/3731569.3764816)、[Tamias[sosp26]](https://dl.acm.org/doi/10.1145/3830418.3843891)、[HyperTurtle[atc25]](https://www.usenix.org/conference/atc25/presentation/zur) |
| **重度或全量内核逻辑卸载** | 范式 1 硬塞，或范式 3 大改内核甚至改 Verifier | 新增传输/存储/分配器 Hook + 放宽 Verifier + 定长 Map | 约 70%–100%（完整 DBMS、传输协议、归并排序、密码学 MAC、安全分配器） | [BPF-DB[sigmod25]](https://dl.acm.org/doi/10.1145/3725272)、[RESYSTANCE[icde26]](https://doi.org/10.1109/icde65706.2026.00231)、[eTran[nsdi25]](https://www.usenix.org/conference/nsdi25/presentation/chen-zhongjie)、[SeaK[sec24]](https://www.usenix.org/conference/usenixsecurity24/presentation/wang-zicheng)、[BUDAlloc[sec24]](https://www.usenix.org/conference/usenixsecurity24/presentation/ahn)、[SwiftSweeper[sp25]](https://ieeexplore.ieee.org/document/11023465/)、[Sealing the Window[sp26]](https://ieeexplore.ieee.org/abstract/document/11573416)、[Netkit[ebpf26]](https://dl.acm.org/doi/10.1145/3837779.3838164) |
| **极薄内核通道 + 用户态旁路** | 主动收缩内核 eBPF 执行，仅借 `AF_XDP` 或极薄分流 | `AF_XDP` 零拷贝通道 | 不到 5% 在内核分流，95% 以上重数据面逻辑留在用户态 | [Revisiting OVS[sigcomm21]](https://doi.org/10.1145/3452296.3472914)、[Tux[vldb26]](https://dl.acm.org/doi/10.14778/3778092.3778096) |

---
