# OpenISAC 系統數學模型與 Control 計畫

以 1223 One_Shot 下行回授為例

本文追蹤一個問題：UE 收到一組複數取樣後，BS 怎麼決定每個子載波用哪種星座、分配多少功率？主線採用 config/1223/One_Shot_15ms 的 BS.yaml 與 UE.yaml，最後以 Run02 的 Plan 3004 驗算。各節「實作」列出程式入口。推導中的期望值說明程式採用的模型，實際執行的是化簡後的有限和、查表及迭代。

## 一、從位元到接收訊號

### 1. 訊框、頻率索引與配置集合

實作｜include/Common.hpp 的 ofdm_subcarrier_active、payload_mask 與 allocation_subcarriers，src/power_control/Phase1Modem.cpp 的 payload_capacity_bits。

令 $F=1250$ 為 FFT 長度，$L=128$ 為循環字首長度，$f_s=125$ MHz。每框有 5457 個符號，含同步、訓練及 TDD 時段。原生 FFT 索引 $k$ 從零起算，實際頻率依有號索引決定。

$$
\kappa_k=\begin{cases}k,&k\le\lfloor(F-1)/2\rfloor,\\ k-F,&\text{其餘},\end{cases}
\qquad f_k=\kappa_k f_s/F .
$$

因此子載波間距為 100 kHz，有效符號長度為 10 微秒，含 CP 的符號長度為 $1378/f_s=11.024$ 微秒。令 $\mathcal A$ 為有效頻點，$\mathcal P$ 為固定 pilot，$I_{mk}$ 表示該資源元素能否承載 payload。求解器使用

$$
\mathcal K=\{k\in\mathcal A\setminus\mathcal P:\exists m,\ I_{mk}=1\},
\qquad N=|\mathcal K|,\qquad B_{\rm cap}=\sum_{m,k:I_{mk}=1} b_{c_k}.
$$

程式逐欄掃描，只要有一列可發資料便納入。此例啟用正負各 500 個頻點，扣掉 16 個 pilot，得到 984 個配置變數對。$B_{\rm cap}$ 則逐個可用資源元素計數。兩者分母不同，不能用 5457 直接乘上每列的理論位元數。

### 2. 頻域映射、IFFT 與 CP

實作｜Phase1Modem.cpp 的 map_payload_bits、include/IdleTxFallback.hpp 的 prepare、src/UE.cpp 的 FFT 縮放。

設 $c_k$ 為星座、$b_{c_k}$ 為每點位元數，$p_k$ 為線性功率。位元由高位到低位組成標籤 $\ell$。資料點正規化為 $\mathbb E|s_c|^2=1$，因此乘上 $\sqrt{p_k}$ 即可使平均能量等於 $p_k$。

$$
\ell=\sum_{i=0}^{b_c-1}u_i2^{b_c-1-i},\quad
X_{mk}=\begin{cases}
\sqrt{p_k}s_{c_k}[\ell],&I_{mk}=1,\\
Z_{mk},&\text{已知參考資源},\\
0,&\text{停用資源}.
\end{cases}
$$

控制資源另依訊框模板填入。令 $a$ 為 reference_scale，程式的基準 IFFT 倍率為 $1/(4\sqrt F)$。將未正規化的反向 FFT 與複製尾端的 CP 合併可寫成

$$
x_m[n]=\frac{a}{4\sqrt F}\sum_{k=0}^{F-1}X_{mk}e^{j2\pi kn/F},
\qquad -L\le n<F .
$$

因指數以 $F$ 為週期，負索引正好對應最後 $L$ 點。若同步後延遲落在 CP 內且符號期間通道近似不變，去 CP 後每條延遲路徑等同循環位移。代入接收 FFT，利用不同頻點的指數和為零，可得

$$
\begin{aligned}
Y_{mk}&=\frac{1}{\sqrt F}\sum_{n=0}^{F-1}y_m[n]e^{-j2\pi kn/F}\\
&=\underbrace{\frac a4\sum_\tau h_m[\tau]e^{-j2\pi k\tau/F}}_{H_{mk}}X_{mk}+W_{mk}.
\end{aligned}
$$

這裡的 $H$ 含發射尺度與接收鏈增益。UE 由參考訊號估得的是這個等效通道。若 CFO 或時間變化造成載波間干擾，該干擾也會進入後續殘差。

## 二、同步、通道估測與回授

### 3. ZC 定時與頻偏

實作｜include/OFDMCore.hpp 的 generate_zc_freq、find_sync_position、estimate_cfo_phase、estimate_cfo_from_training_symbol，src/UE.cpp 的同步搜尋與 sync_offset_。

同步根值 $u=29$。程式先生成長度 $F$ 的頻域序列，再將未啟用位置清零。令 $z[n]$ 為同步器所用的時域模板，$r[n]$ 為接收樣本。

$$
Z_k=\mathbf1_{\mathcal A}(k)e^{-j\pi u k(k+(F\bmod 2))/F},\quad
C[d]=\sum_n r[d+n]z[n]^*,\quad d_*=\arg\max_d|C[d]|^2 .
$$

滑動相關以 FFT 實現。判斷峰值時使用峰值功率與全部視窗平均功率的比值，接近的候選峰可再以直接相關比較。同步符號位置為 $m_s=1$，因此還要扣除它相對框首的位置及設定的目標峰值，再加入預測延遲。

$$
\Delta n=d_*-m_s(F+L)-n_{\rm desired}+n_{\rm predictive}.
$$

正值再對每框樣本數取餘數。CP 與尾端相隔 $F$ 點，頻偏 $\nu$ 使第二個樣本多出 $2\pi\nu F/f_s$ 的相位。令 $t_m$ 是 CP 起點，程式先合併複數相關再取角度。

$$
P_F=\sum_m\sum_{i=0}^{L-1}r[t_m+i]^*r[t_m+i+F],\quad
\hat\nu_F=\frac{f_s}{2\pi F}\arg P_F .
$$

主值只能辨識相差整數倍 100 kHz 的候選。另以訓練符號有效段 $v_i$、週期 $D=25$ 計算

$$
\begin{aligned}
P_D&=\sum_{i=0}^{F-D-1}v_i^*v_{i+D},\qquad \hat\nu_D=\frac{f_s}{2\pi D}\arg P_D,\\
\eta_D&=\frac{|P_D|^2}{\max\{(\sum_i|v_i|^2)(\sum_i|v_{i+D}|^2),10^{-12}\}} .
\end{aligned}
$$

兩個能量和使用相同配對範圍。訓練估測有效且相關品質過門檻時，可用較大的無歧義範圍協助選擇 CP 候選。對選定頻偏的補償相位為 $-2\pi\hat\nu n/f_s$。

### 4. 同步符號 LS、全頻帶分支與時間內插

實作｜OFDMCore.hpp 的 estimate_from_sync_lmmse、estimate_snr_from_impulse_response，UE.cpp 的 _estimate_midframe_pilot_ls、_interpolated_channel_for_symbol。

先固定一個 bin。將複數誤差平方展開，對 $h^*$ 微分，得到

$$
\begin{aligned}
J(h)&=|Y-hZ|^2=|Y|^2-hZY^*-h^*Z^*Y+|h|^2|Z|^2,\\
\partial J/\partial h^*&=-Z^*Y+h|Z|^2=0,\\
\hat H_k&=\begin{cases}Y_{m_s k}Z_k^*/|Z_k|^2,&|Z_k|^2>10^{-12},\\0,&\text{其餘}.\end{cases}
\end{aligned}
$$

1223 關閉 DC 且頻帶部分占用，函式偵測到零參考後直接回傳上述 LS。停用位置的零代表缺少觀測。診斷用 SNR 取有效頻點平均接收功率除以非 DC 空頻點平均功率，再減一並設下限 $10^{-4}$。這個值與回授的 pilot 殘差分開計算。

只有全頻帶都有參考值時，才走時域 Wiener 縮放。令 $h[n]$ 為 LS 向量經含 $1/F$ 的 IFFT。以頭 $L$ 點估訊號加雜訊，其餘估雜訊，得到

$$
\begin{aligned}
E_0&=\frac1L\sum_{n<L}|h[n]|^2,\quad E_1=\frac1{F-L}\sum_{n=L}^{F-1}|h[n]|^2,\\
\rho&=\max\left(10^{-4},\frac{\max(E_0-E_1,0)}{\max(E_1,10^{-10})}\right),\\
\hat H&=\operatorname{FFT}\left\{h[n]\frac{\rho}{1+\rho}\mathbf1_{\{n<L\ \mathrm{or}\ n\ge F-L\}}\right\}.
\end{aligned}
$$

其中縮放量來自最小化 $(1-w)^2\rho+w^2$，導數為 $2(w-1)\rho+2w$。估 SNR 的區段與保留 tap 的區段不同，後者還保留尾端。

框內已知單位能量 pilot 直接用 $Y_{ak}Z_{ak}^*$ 建立錨點。當符號 $m$ 介於錨點 $a_0,a_1$，以兩端時間距離作複數線性內插。

$$
t=\frac{m-a_0}{a_1-a_0},\qquad H^{(m)}_k=(1-t)\hat H_{a_0k}+t\hat H_{a_1k}.
$$

兩端相同則直接使用該錨點，沒有內插資料時用同步估測。解調可逐符號換通道。回授預設取同步估測，指定 late_dl_csi_zc_symbol 才改取對應錨點。

### 5. Pilot 相位、雜訊及保守回授

實作｜UE.cpp 的 _fit_symbol_pilot_phase、_estimate_equalizer_noise_var_from_pilots、FeedbackMeasurement，OFDMCore.hpp 的 weightedlinearRegression，CsiFeedback.cpp 的 conservative_csi_groups、feedback_solver_gains。

對可用 pilot 設 $D_k=H^{(m)}_k Z_k$。去除通道和已知符號後，取相位並依 pilot 順序展相。逐符號追蹤分支將共同旋轉與隨頻率變化的相位分開估計。

$$
\theta_k=\operatorname{unwrap}\arg(Y_{mk}D_k^*/|D_k|^2),\quad
w_k=\max(|D_k|^2,w_{\min}),\quad
\min_{\alpha,\beta}\sum_k w_k(\theta_k-\alpha-\beta\kappa_k)^2 .
$$

令 $S_i=\sum w_k\kappa_k^i$、$T_i=\sum w_k\kappa_k^i\theta_k$。兩個偏導為零給出 $S_0\alpha+S_1\beta=T_0$、$S_1\alpha+S_2\beta=T_1$。非退化時

$$
\beta=\frac{S_0T_1-S_1T_0}{S_0S_2-S_1^2},\qquad
\alpha=(T_0-\beta S_1)/S_0 .
$$

回授估噪函式另有自己的相位規則。若使用框內錨點，預測相位為零；若使用原始同步通道，取全域每符號係數 $\alpha_g,\beta_g$。設資料符號數為 $M_d$，從第零列開始每隔 $\max(1,\lceil M_d/8\rceil)$ 列取樣，最多八列。

$$
\begin{aligned}
\phi_{mk}&=\begin{cases}0,&\text{使用框內通道},\\
(m-m_s)(\alpha_g+\beta_g\kappa_k),&\text{使用同步通道},\end{cases}\\
e_{mk}&=Y_{mk}-H^{(m)}_k Z_ke^{j\phi_{mk}},\\
\hat\sigma^2&=\max\left(10^{-12},\frac1{|\mathcal E|}\sum_{(m,k)\in\mathcal E}|e_{mk}|^2\right).
\end{aligned}
$$

$\mathcal E$ 僅含索引有效且通道功率有限並高於門檻的 pilot。少於或等於八個殘差時回授使用無效值，不能送出正常量測。這個估計會包含殘餘相位及估測誤差，沒有設樂觀的上限。

令群寬為 $G$，$j(k)=\lfloor k/G\rfloor$。UE 把停用位置填為 $10^{30}$，對原生順序的連續群組取最小值，轉 float 若向上捨入便退回下一個較小值。全空群組不參與有效通道統計。對第 $i$ 次量測有

$$
g_{ij}=\min_{\substack{k\in\mathcal A\\j(k)=j}}|\hat H_{ik}|^2,\quad
q_{ik}(a)=\frac{g_{i,j(k)}}{\hat\sigma_i^2}\left(\frac{a}{a_i}\right)^2 .
$$

因振幅比為 $a/a_i$，功率比要平方。BS 驗證 token、波形、計畫、FFT 長度、群寬、增益及時效。此例 $G=1$，有效回授的年齡需同時符合 512 框及 2000 ms 的上限。一般 One_Shot 未使用快速 profile 時，首次求解採各次原始尺度，另保留單位尺度的最差值。

$$
q_k^{(0)}=\min_i\frac{g_{i,j(k)}}{\hat\sigma_i^2},\qquad
u_k=\min_i\frac{g_{i,j(k)}}{\hat\sigma_i^2a_i^2},\qquad
q_k^{\rm check}=a_{\rm new}^2u_k .
$$

實作｜BS.cpp 的 measured_first、unit_scale_snr 與 Collecting。增益跨次變動會使收集失敗。兩個最小值各自更新，取最小值的量測不一定相同。這條路徑未呼叫 Phase3CsiAccumulator 的 EWMA 與均值正規化。

## 三、Control 計畫的目標與限制

### 6. 星座、能量矩與 BER 反算

實作｜src/power_control/Constellation.cpp 的 square_qam、apsk、table_i_apsk、finish_definition，Phase2Optimizer.cpp 的 inverse_q、required_symbol_snr，include/power_control/ApskBerTable.hpp。

對 $M=2^{b_c}$ 個點，方形 QAM 將標籤高低兩半分成 I、Q 的 Gray 碼。每軸以 $\sqrt M-1-2\operatorname{GrayDecode}(g)$ 取電平。QPSK 的 00 因而落在第一象限。APSK 按環及環內索引依序編號，第 $r$ 環有 $n_r$ 點時

$$
z_{r,l}=R_r\exp\{j(2\pi l/n_r+\delta_r)\},\quad 0\le l<n_r .
$$

8、16、32 APSK 的點數分別為 $(4,4),(4,12),(8,8,16)$，半徑為 $(1,2.85),(1,1.90),(1,1.50,2)$。由第一環起交替使用零與 $\pi/n_r$ 偏移。另一路 Table I 以 $r=1,\ldots,\lfloor\sqrt{2M/\alpha_M}\rfloor$ 建環，除最後一環收剩餘點外，$n_r=\alpha_Mr$，半徑 $R_r=r-C\sqrt r+B$。各型的 $(\alpha_M,B,C)$ 與偏移角直接取自星座目錄。

所有點先去均值再縮放。假設等機率發送，程式計算的兩個矩為

$$
\bar z=\frac1M\sum_lz_l,\quad s_l=\frac{z_l-\bar z}{\sqrt{M^{-1}\sum_i|z_i-\bar z|^2}},
\quad \mu_c=\frac1M\sum_l|s_l|^4,\quad \xi_c=\frac1M\sum_l|s_l|^{-2}.
$$

因此 $\operatorname{Var}(|s|^2)=\mu_c-1$。QPSK 的兩個矩均為 1。16QAM 能量為 $0.2,1,1.8$，機率為 $1/4,1/2,1/4$，故 $\mu=1.32$、$\xi=17/9$。兩個矩分別決定 MF 的能量起伏與 RF 的除法雜訊。

令 $\gamma$ 為符號 SNR，$\epsilon$ 為 BER 門檻。程式以 $Q(x)=\operatorname{erfc}(x/\sqrt2)/2$ 計算尾機率，在 $[0,16]$ 做 120 次二分反解。QPSK 每軸分得一半符號能量與一半雜訊，故位元錯誤模型為 $Q(\sqrt\gamma)$。方形 QAM 使用相鄰判決邊界近似，單軸平均有 $2(1-1/\sqrt M)$ 個相鄰方向。兩軸合計再除以每點位元數，得到

$$
\begin{aligned}
C_M&=\frac4{b_c}(1-M^{-1/2}),\qquad
P_b^{\rm QAM}\simeq C_M Q\left(\sqrt{3\gamma/(M-1)}\right),\\
\gamma_{\rm QPSK}&=[Q^{-1}(\epsilon)]^2,\quad
\gamma_{\rm QAM}=\frac{M-1}{3}[Q^{-1}(\epsilon/C_M)]^2 .
\end{aligned}
$$

APSK 以點對距離和標籤的 Hamming 距離 $d_H$ 建立離線界。沿兩點連線投影時，錯誤需要跨越距離的一半，投影雜訊變異數為 $1/(2\gamma)$。各競爭點的成對錯誤機率加總，得到建表模型

$$
P_b\le\frac{1}{Mb_c}\sum_l\sum_{i\ne l}d_H(l,i)
Q\left(\sqrt{\gamma|s_l-s_i|^2/2}\right).
$$

執行時直接取線性 SNR。令 $x=-\log_{10}\epsilon$，若 $x\le9$，零起算的欄位為 $\max(0,\lceil25(x-1)-10^{-12}\rceil)$。例如 $10^{-3}$ 取第 50 欄。若 $x>9$，改以最小點距離代替所有距離。因每個位元有一半標籤不同，權重總和除以 $Mb_c$ 為 $M/2$，所以

$$
\gamma_{\rm APSK,ext}=\frac{2}{d_{\min}^2}
\left[Q^{-1}\left(\frac{2\epsilon}{M}\right)\right]^2 .
$$

### 7. 從回授得到功率下限

實作｜Phase2Optimizer.cpp 的 make_minimum_power_matrix、minimum_power_for_ber，Phase3BsController.cpp 的 generate_phase3_plan_candidate。

若求解器的通訊增益為 $g_k$，雜訊為 $n_c$，則 $\gamma=p_kg_k/n_c$。把 $\gamma\ge\gamma_c(\epsilon)$ 對 $p_k$ 解出，並加上程式的數值保護，得到

$$
L_{kc}=\frac{\gamma_c(\epsilon)n_c}{\max(g_k,10^{-12})}.
$$

下行回授已含雜訊，故 $g_k=q_k,\ n_c=1$。被 allowed_constellations 排除的星座設為無窮大。僅感測且關閉通訊 BER 時，允許星座下限為零。組內最低增益會提高同組所有配置的下限；群寬為一時只影響該 bin。

### 8. 混合離散與連續的最佳化

實作｜Phase2Optimizer.cpp 的 optimize_frequency_selective_joint_allocation、project_selection。以下總和均對 $\mathcal K$ 計算，$P_T=N\bar P$。

$$
\begin{aligned}
\min_{\{c_k,p_k\}}\quad &J=\sum_k f_{k,c_k}(p_k)\\
\text{使得}\quad & c_k\in\mathcal C_k=\{c:L_{kc}\le P_{\max}\},\\
&L_{k,c_k}\le p_k\le P_{\max},\qquad \sum_kp_k=P_T,\\
&R(\mathbf c)=N^{-1}\sum_kb_{c_k}\ge R_{\min}.
\end{aligned}
$$

給定星座後，各功率區間的和仍是一個區間，故功率可行的充要條件為每個區間非空且 $\sum_kL_{k,c_k}\le P_T\le NP_{\max}$。速率還要獨立檢查。若某載波無候選，即使其餘載波很強也無法構成完整配置。1223 採 $\bar P=1$、$P_{\max}=2$、$R_{\min}=2.1$、$\epsilon=10^{-3}$。

### 9. 感測接收器、解析 SINR 與搜尋成本

實作｜include/SensingReceiver.hpp 的 filter_sample，Phase2Optimizer.cpp 的 mf_coefficients、candidate_objective、evaluate_phase2_sensing_metric，Phase3BsController.cpp 的 solve_candidate、set_candidate_metrics，Common.hpp 的 finalize_sensing_mask_config。

令感測回波為 $Y^s=H^sX+V$。在有效參考點，匹配濾波與倒數濾波分別為

$$
Z_{\rm MF}=Y^sX^*=H^s|X|^2+VX^*,\qquad
Z_{\rm RF}=\frac{Y^sX^*}{|X|^2}=H^s+V/X .
$$

無效參考輸出零，RF 對功率不超過 $10^{-12}$ 的點也輸出零。感測通道校正需要 $Y^s/X$ 時，MF 結果還要除以參考功率。以下推導是配置器的解析模型，將 $N$ 個 payload 視作連續的模型索引，忽略實際 pilot 缺口。

令 $M_s$ 為同調符號數，$w_m$ 為時間權重。對獨立、等機率的符號，將各符號能量加權平均，獨立項的變異數按權重平方相加。

$$
v=\frac{\sum_mw_m^2}{(\sum_mw_m)^2},\quad
U_k=p_k\frac{\sum_m w_m|s_{mk}|^2}{\sum_m w_m},\quad
\mathbb E U_k=p_k,\quad \operatorname{Var}U_k=vp_k^2(\mu_{c_k}-1).
$$

定義 $P=\sum p_k$、$S_2=\sum p_k^2$、$D_4=\sum p_k^2(\mu_{c_k}-1)$。對齊目標後，零延遲的 MF 峰值為 $U_k$ 之和。其期望功率等於均值平方加變異數。再對未正規化 DFT 用 Parseval 定理，扣掉主峰可得旁瓣總功率。

$$
\begin{aligned}
A_l&=\sum_{k=0}^{N-1} U_k e^{-j2\pi kl/N},\quad S=\mathbb E|A_0|^2=P^2+vD_4,\\
\sum_l\mathbb E|A_l|^2&=N\sum_k\mathbb E U_k^2=N(S_2+vD_4),\\
I_\Sigma&=N(S_2+vD_4)-S=(N-1)vD_4+NS_2-P^2 .
\end{aligned}
$$

令 $C$ 為 clutter_power_other，$n_s$ 為感測雜訊功率。其他延遲平均分攤雜波，MF 噪聲經乘上 $X^*$ 後每點貢獻 $n_svp_k$。RF 的訊號峰值振幅為 $N$，每點除以 $X$ 後的雜訊貢獻為 $n_sv\xi_{c_k}/p_k$。報表使用

$$
\Gamma_{\rm MF}=\frac{P^2+vD_4}{C I_\Sigma/(N-1)+n_svP},\qquad
\Gamma_{\rm RF}=\frac{N^2}{n_sv\sum_k\xi_{c_k}/p_k}.
$$

實作對分母設 double 機器精度下限。發射尺度確定後，apply_phase3_tx_reference_scale 將 $n_s$ 換成 $n_s/a^2$ 再計算報表。

搜尋時固定 $P=P_T$，將 MF 分母乘以 $N$ 並移去與配置無關的項，得到 $CN[vD_4+NS_2/(N-1)]$。這解釋程式中的二次係數。分子仍含 $vD_4$，因此這一步只化簡分母，不能據此宣稱直接最大化完整 SINR。RF 則可直接移去固定尺度。

$$
\begin{aligned}
A_c&=CN\left[v(\mu_c-1)+\frac{N}{N-1}\right],\\
a_{kc}&=A_c/d_k,\qquad h_{kc}=\xi_c/d_k,\\
f^{\rm MF}_{kc}(p)&=a_{kc}p^2,\qquad
f^{\rm RF}_{kc}(p)=h_{kc}/p .
\end{aligned}
$$

$d_k$ 表示低階求解器收到的感測參數。1223 的 dense、One_Shot、analytic、MF 組合自動啟用 paper_mf，清除接收窗權重，故 $d_k=1$、$v=1/80$。此模式回報的感測指標為 $\Gamma_{\rm MF}$，成本 $J$ 另列。

若走 configure_phase3_receiver_window，令 $w_L(i)=0.54-0.46\cos(2\pi i/(L-1))$，單點窗取 1。時間窗給出 $v$，頻率窗使用位移後的索引 $i=(k+\lfloor F/2\rfloor)\bmod F$。此時 solve_candidate 將 $d_k=1/w_F(i)^2$ 傳入。只要有 payload 索引或接收權重，該函式就重建此向量，無權重時填 1。僅兩者均空時才直接傳遞輸入的 sensing 向量。一般模式的 channel_weighted_sensing_metric 在此控制層記為 $1/J$。

## 四、求解、發射與計畫同步

### 10. 逐載波選擇、對偶更新與功率重分配

實作｜Phase2Optimizer.cpp 的 inner_update、run_projected_subgradient、project_selection、allocate_with_lower_bounds、refine_dual_solution、uniform_solution。以下先推導 paper_mf，再列出會改變解法的分支。

#### 10.1 解除跨載波耦合

每個 bin 的功率區間只依賴自身選擇。使不同 bin 相互影響的是總功率與最低速率。為前者引入自由乘子 $\psi$，為 $R_{\min}-R\le0$ 引入 $\lambda\ge0$。採用程式的符號方向，整理得

$$
\begin{aligned}
\mathcal L&=J+\psi(P_T-\sum_kp_k)+\lambda(R_{\min}-R)\\
&=\psi P_T+\lambda R_{\min}+
\sum_k\left(a_{k,c_k}p_k^2-\psi p_k-\lambda b_{c_k}/N\right).
\end{aligned}
$$

固定乘子後，每項獨立。設 $[x]_l^u=\min(u,\max(l,x))$。二次式的導數為 $2a_{kc}p-\psi$，二階導數為正，故區間最小值為

$$
\begin{aligned}
\tilde p_{kc}&=\left[\frac{\psi}{2a_{kc}}\right]_{L_{kc}}^{P_{\max}},\\
D_{kc}&=a_{kc}\tilde p_{kc}^2-\psi\tilde p_{kc}-\lambda b_c/N,\\
\tilde c_k&\in\arg\min_{c\in\mathcal C_k}D_{kc},\qquad \tilde p_k=\tilde p_{k,\tilde c_k}.
\end{aligned}
$$

提高 $\psi$ 會提高未碰界的功率，提高 $\lambda$ 則讓高位元數星座的相對成本下降。paper_mf 視差值不超過 $10^{-12}\max(1,|D_{kc}|)$ 為同價，保留低、高位元兩端。先選低端，若缺少 $N(R_{\min}-R)$ 位元，依載波順序把同價項改成高端，直到補足或用盡。

#### 10.2 初始化與次梯度

paper_mf 僅接受 MF、$v=1/M_s$、全部 $d_k=1$。取 $\psi_1=2\bar P\min_c A_c$。固定此值，兩個星座的成本差對 $\lambda$ 呈線性，高速星座斜率更負，故所選速率非遞減。程式從零開始試探上界，接著試 1、2、4 等，最多 64 次，再二分最多 52 次，取達標的上界為 $\lambda_1$。

令 $\Delta_t=P_T-\sum_k\tilde p_k$、$e_t=R_{\min}-R(\tilde{\mathbf c})$。它們分別是拉格朗日式中乘子的係數。訓練步長使用設定的 bilevel_step_power，預設為 0.02。

$$
s_t=\frac{s_P}{\sqrt t},\qquad
\psi_{t+1}=\psi_t+s_t\Delta_t,\qquad
\lambda_{t+1}=\max(0,\lambda_t+s_te_t).
$$

注意此處兩個乘子都用 $s_t$。更新採用內層的原始功率；若改用下一節重分配後的功率，總和已等於 $P_T$，功率殘差就會消失。每輪另外保留通過投影的可行方案。1223 設定最多 100 輪、每次求解預算 200 ms，逾時檢查會拋出錯誤。

#### 10.3 固定星座後的連續最適解

先檢查速率、逐點峰值與下限總和。對固定星座寫 $a_k=a_{k,c_k}$、$L_k=L_{k,c_k}$，引入下、上界乘子 $\ell_k,r_k\ge0$。一階條件與互補鬆弛為

$$
2a_kp_k-\nu-\ell_k+r_k=0,\quad
\ell_k(p_k-L_k)=0,\quad r_k(P_{\max}-p_k)=0 .
$$

自由載波滿足 $p_k=\nu/(2a_k)$。去掉所有載波共有的因子，取權重

$$
W_k^{\rm MF}=\frac{d_k}{v(\mu_{c_k}-1)+N/(N-1)},\qquad
p_k=[\eta W_k]_{L_k}^{P_{\max}} .
$$

令 $\mathcal F$ 為自由集合，$\mathcal B$ 為已固定集合。對自由項求和便可消掉乘子

$$
\eta=\frac{P_T-\sum_{k\in\mathcal B}p_k}{\sum_{k\in\mathcal F}W_k},\qquad
T=\sum_{k\in\mathcal B}p_k+\sum_{k\in\mathcal F}[\eta W_k]_{L_k}^{P_{\max}} .
$$

若 $T>P_T$，需降低 $\eta$，因此只固定已低於下限的項；若 $T<P_T$，則只固定已超過上限的項。其餘重新分配，直到總量誤差不超過 $10^{-10}$ 或沒有新項可鎖定。這個單向鎖定來自截斷總和對 $\eta$ 的單調性。

候選成本優於目前最佳值才替換。若差距不超過 $10^{-10}\max(1,|J_{\rm best}|)$，取速率較低者。固定星座的子問題是凸問題，有限次離散搜尋只保證回傳經檢查的可行候選，沒有全域最優證明。

#### 10.4 RF、一般搜尋與等功率模式

RF 以 $\rho(\sum p_k-P_T)$ 放入功率限制，符號方向與 MF 相反。對 $h_{kc}/p+\rho p$ 微分得到 $-h_{kc}/p^2+\rho=0$，故

$$
\tilde p_{kc}=\left[\sqrt{h_{kc}/\rho}\right]_{L_{kc}}^{P_{\max}},\quad
D_{kc}=h_{kc}/\tilde p_{kc}+\rho\tilde p_{kc}-\lambda b_c/N .
$$

$\rho$ 下限為 $10^{-12}$，成本計算的除數另有機器精度保護。固定星座後由相同導數得到 $W_k^{\rm RF}=\sqrt{h_{k,c_k}}$，沿用前述截斷重分配。

一般搜尋以全部載波和目錄組合取排序後第 $\lfloor n/2\rfloor$ 個值作中位數（零起算）。初值為

$$
\psi_1=2\bar P\operatorname{med}(a_{kc}),\quad
\rho_1=\operatorname{med}(h_{kc})/\bar P^2,\quad
\lambda_1=\max(0,(R_{\min}-2)/2).
$$

一般 MF 將更新後的 $\psi$ 設下限 $10^{-12}$。RF 與一般模式的速率更新為

$$
\rho_{t+1}=\max(10^{-12},\rho_t-s_t\Delta_t/P_T),\quad
\lambda_{t+1}=\max(0,\lambda_t+s_R e_t/\sqrt t).
$$

一般分支還比較單一星座配置及對偶網格。MF 的功率乘子在初值的 0.25 到 2 倍間線性取樣，RF 在 $10^{-4}$ 至 1 間對數取樣。速率價格由零到設定上限線性取樣，網格直接扣除 $\lambda_{\rm grid}b_c$，相當於前式的 $\lambda_{\rm grid}=\lambda/N$。限制星座目錄時還會比較等功率參考與重投影。paper_mf 非等功率分支略過這些加搜。

等功率模式固定 $p_k=\bar P$。令 $B=\lceil NR_{\min}-10^{-9}\rceil$，$D_i(r)$ 為前 $i$ 個載波累積到飽和位元數 $r$ 的最低成本。初值 $D_0(0)=0$，其餘為無窮大。對每個符合 $L_{ic}\le\bar P+10^{-12}$ 的選擇更新

$$
r'=\min(B,r+b_c),\quad
D_{i+1}(r')\leftarrow\min\{D_{i+1}(r'),D_i(r)+f_{ic}(\bar P)\}.
$$

超過目標後不再區分多出的位元，因為未來只需知道是否達標。紀錄前驅與星座，從 $D_N(B)$ 逆推。若終點不可達，等功率模式無解。

### 11. 發射尺度、重試、啟用與 UE 解調

實作｜Phase3BsController.cpp 的 solve_candidate、check_one_shot_backoff，BS.cpp 的 power_control_digital_backoff、max_backoff_retries，IdleTxFallback.hpp、TxPowerNormalization.hpp、Phase4PlanProtocol.cpp。

先把 $N$ 個解填回原生 FFT 位置。非 payload 用平均功率與所選星座中位元數最高者占位，這些位置不以該配置調變。完整陣列的 total_power 可為 $F\bar P$，驗證最佳化時應取 $N\bar P$。

為限制最壞的單點能量，BS 先算退讓倍率 $B_{\rm tx}$。令 $x_0$ 為已除以退讓倍率的整框時域樣本，樣本數為 $N_x$。RMS 目標為 $r_0$ 時

$$
\begin{aligned}
B_{\rm tx}&=\sqrt{\max(1,\max_{k\in\mathcal K}p_k\max_l|s_{c_k}[l]|^2)},\\
g_{\rm rms}&=\frac{r_0}{\sqrt{N_x^{-1}\sum_n|x_0[n]|^2}},\qquad
a_{\rm new}=g_{\rm rms}/B_{\rm tx}.
\end{aligned}
$$

目標為零時直接用 $g_{\rm rms}=1$。1223 目標為 0.10，統計涵蓋 CP、控制與靜默樣本。若 $g_{\rm rms}^2\max_n|x_0[n]|^2>1$ 則拒絕波形。這也解釋為何頻域平均功率相同，兩份計畫仍可能有不同的實際尺度。

回到第 5 節保留的 $u_k$，逐一檢查

$$
p_k+10^{-8}\ge\frac{\gamma_{c_k}(\epsilon)}{\max(a_{\rm new}^2u_k,10^{-12})}.
$$

若失敗，以更新的 $q_k^{\rm check}$ 重解，保留原始 $u_k$，避免反覆乘上歷次尺度。初次之外最多重試三次。全部通過才可進入後續計畫流程。

一般候選的計畫編號與預定啟用框分別為

$$
{\rm ID}={\rm ID}_{\rm base}+{\rm update\_sequence},\qquad
f_{\rm act}=f_{\rm source}+L_{\rm lead}.
$$

若 require_next_frame 生效，改用來源框加一。One_Shot 尚需手動啟用與動態 ACK。BS 檢查 ID、activation_frame、plan_tag 與實際發送計畫是否吻合，再記錄 UE 驗證。預定框、BS 啟用事件和 UE 驗證是三個不同時間點。

實作｜UE.cpp 的 equalizer_noise_var_est，OFDMCore.hpp 的 compute_mmse_inverse、equalize_symbol，Phase1Modem.cpp 的硬判決與 LLR。

對單位能量輸入，最小化線性等化誤差 $|GH-1|^2+n_e|G|^2$，對 $G^*$ 微分得 $(|H|^2+n_e)G=H^*$。加入幅度保護後，設 $\phi$ 為當前補償相位，

$$
G=\frac{H^*}{\max(|H|^2,\delta)+\max(n_e,0)},\qquad z=GYe^{-j\phi}.
$$

此例 $\delta=10^{-6}$。MMSE 的 pilot 殘差使用全部可用資料列，有限估值截在 $[10^{-6},10^6]$，失敗時回退到由 SNR 與平均通道功率換算的雜訊。令 $n_{\rm LLR}$ 為傳入解調器的正雜訊變異數。硬判決將 $z$ 除以 $\sqrt{p_k}$ 再找最近點。軟判決對每個位元兩側分別找最小平方距離，以最大項近似對數似然和。

$$
\begin{aligned}
\hat l&=\arg\min_l |z/\sqrt{p_k}-s_{c_k}[l]|^2,\\
d_i(b)&=\min_{l:\operatorname{bit}_i(l)=b}|z-\sqrt{p_k}s_{c_k}[l]|^2,\\
{\rm LLR}_i&=\left[(d_i(1)-d_i(0))/n_{\rm LLR}\right]_{-10^6}^{10^6}.
\end{aligned}
$$

正 LLR 偏向位元 0。此處的按位距離使用縮放後星座；若先把樣本除以振幅，雜訊變異數也要同步換算。

## 五、以錄製資料驗算

### 12. Run02 的 Plan 3004

資料｜D:/SDR/Experiment Result/1223 下的 Run02_Plan3004/UE_H.csv、CSI_Plan3004.csv、Plan3004.json，另對照 BS 與 UE run02 的 events.jsonl 以及 BS.log。下列數字由既有記錄重算，未重新發射。

#### 12.1 從複數 CSI 到門檻

BS 空中框 98、161、193、225 分別對應 UE 量測框 83、146、178、210。以 bin 1 為例，第一筆同步錨點的實部與虛部給出

$$
|\hat H_{83,1}|^2=(-0.02311353)^2+(0.00358326)^2\simeq0.000547075 .
$$

四次功率增益依序約為 $(547.075,545.068,554.655,564.383)\times10^{-6}$。用 UE 日誌顯示的雜訊 $(25,23,22,24)\times10^{-6}$ 相除，得到約 $(21.88,23.70,25.21,23.52)$。可見通道功率最低的第二筆並非 SNR 最差的一筆。日誌雜訊已四捨五入，不能用它精確復原整份回授。以下採用 CSV 儲存的最終尺度增益。

$$
\begin{aligned}
q_1&=21.95981925,\quad \gamma_{\rm QPSK}=9.549536,\quad \gamma_{\rm 16QAM}=45.112834,\\
L_{1,\rm QPSK}&=9.549536/q_1=0.434864,\qquad L_{1,\rm 16QAM}=2.054335>2.
\end{aligned}
$$

bin 1 的 16QAM 超出峰值。計畫選 QPSK、$p_1=0.99936624$，預估符號 SNR 為 $21.945902$。相較之下 bin 886 的 $q=44.61887222$，16QAM 下限為 $1.01107069$，配置功率為 $1.01107082$，正好貼近下限。

#### 12.2 全頻帶與求解事件

984 個 payload 中有 934 個 QPSK、50 個 16QAM。以 CSV 的 role 篩選後逐列加總，可驗證

$$
\begin{aligned}
R&=(934\times2+50\times4)/984=2.101626,\\
\sum_kp_k&\simeq984,\qquad\max_kp_k=1.024908,\qquad
\min_k\frac{p_kq_k}{\gamma_{c_k}}=1.00000013 .
\end{aligned}
$$

上述最小比值僅代表通過模型門檻。以實際功率平方和 $S_2=984.01209534$、$D_4=16.38258851$、$C=1$、$v=1/80$ 代入第 9 節，得到

$$
\begin{aligned}
J_{\rm MF}&=984\left(\frac{D_4}{80}+\frac{984}{983}S_2\right)=969454.42,\\
\Gamma_{\rm MF}&=\frac{984^2+D_4/80}
{D_4/80+(984S_2-984^2)/983+(0.0094/a^2)984/80}\\
&\simeq 2682323.09,\qquad a=0.8957864642 .
\end{aligned}
$$

成本與 BS.log 的 969454 一致，解析指標與 Plan3004.json 的 matched_filter_metric 一致。日誌顯示第一次尺度檢查失敗、第二次通過。四次回授得到 $3000+4=3004$，預定框為 $225+64=289$。BS 的 ACK 與啟用事件記於框 322，之後另有 one_shot_plan_verified_by_ue。單看候選檔內的狀態無法判定實際啟用時間。

### 13. 通訊與感測驗證的分母

實作｜UE.cpp 的 ber_decoded、bler，tests/dc_null_dynamic_sweep.py 的 goodput，實驗目錄 1223_VM_PaperMF/ABC40/analyze.py 的離線分析。

UE 在資料可比對時統計位元錯誤；未成功的封包另計入區塊錯誤。設 $B_e,B_c$ 為錯誤與已比對位元數，$N_e,N_s$ 為預期與成功封包數。

$$
{\rm BER}_{\rm decoded}=\frac{B_e}{B_c},\qquad
{\rm BLER}=\frac{\max(0,N_e-N_s)}{N_e}.
$$

分母為零時報 NaN。AWGN 反算門檻、解碼後 BER 與掉包率各有不同意義。軟體測試腳本另以收到的正確封包集合計有效吞吐量，該腳本固定每包 1040 bytes，扣除 13 秒測試開銷。

$$
G_{\rm test}=\frac{|\mathcal R_{\rm received}|\times1040\times8}
{10^6\max(T_{\rm seconds}-13,1)}\quad\text{Mbit/s}.
$$

這個分母只適用該測試，不能套到 Run02 的實機資料。配置器的 $R$ 是每個 payload 子載波的平均映射位元數，不含封包錯誤、編碼或 TDD 占空比。

#### 13.1 距離與都卜勒

實作｜src/SensingChannel.cpp 的視窗、距離 IFFT 與都卜勒 FFT，以下數值慣例採 ABC40 的 NumPy 離線路徑。令 $Y^f_{mk}$ 為 sensing_channel_pre_mti，$M_d'=45$、$F'=1024$ 為該模擬陣列大小，$W_{mk}=w_{M_d'}(m)w_{F'}(k)$ 為雙軸 Hamming 窗。

$$
\begin{aligned}
r_m[l]&=\frac1{F'}\sum_{k=0}^{F'-1}Y^f_{mk}W_{mk}e^{j2\pi kl/F'},\\
P[j,l]&=\left|\sum_{m=0}^{M_d'-1}r_m[l]e^{-j2\pi jm/M_d'}\right|^2 .
\end{aligned}
$$

延遲使頻率軸產生負斜率相位，IFFT 在對應延遲相加。都卜勒使符號軸產生正斜率相位，FFT 在對應頻率相加。此處沿用分析腳本的原生輸出索引，並未將目標移到圖中央。

#### 13.2 旁瓣與同列背景

ABC40 先驗證全圖峰值位於 $(4,20)$，再取主瓣集合 $\mathcal M=\{3,4,5\}\times\{19,20,21\}$。令 $P_*=P[4,20]$，$P_s$ 為主瓣清零後的功率圖。該腳本使用功率比，故取 $10\log_{10}$。

$$
\begin{aligned}
{\rm PSLR}&=10\log_{10}\frac{\max_{j,l}P_s[j,l]}{P_*},\\
{\rm ISLR}&=10\log_{10}\frac{\sum_{j,l}P_s[j,l]}{\sum_{(j,l)\in\mathcal M}P[j,l]},\\
P_{\rm bg}&=\frac{\sum_lP_s[4,l]}{F'-3},\qquad
{\rm SINR}_{\rm row}=10\log_{10}\frac{P_*}{P_{\rm bg}} .
\end{aligned}
$$

PSLR 比較最大旁瓣與峰值，ISLR 比較兩區總能量，兩者在此定義下越低越好。同列背景只取目標都卜勒列，與第 9 節解析 SINR 的統計範圍不同。比較等功率、傳統星座與完整星座時，應保持相同窗函數、主瓣遮罩及測試通道。ABC40 是 VMware 模擬的固定目標分析，不能把該座標或數值直接當作 Run02 的硬體量測。
