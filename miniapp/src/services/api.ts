import Taro from '@tarojs/taro';

const BASE_URL = 'https://api.example.invalid'; // 部署时替换为真实后端 HTTPS 域名

export async function request<T>(
  path: string,
  method: 'GET' | 'POST' = 'GET',
  data?: Record<string, unknown>
): Promise<T> {
  const token = Taro.getStorageSync('auth_token') as string;
  const res = await Taro.request({
    url: `${BASE_URL}${path}`,
    method,
    data,
    header: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });
  if (res.statusCode === 401 && token) {
    Taro.removeStorageSync('auth_token');
    void Taro.navigateTo({ url: '/pages/login/index' });
  }
  if (res.statusCode >= 400) {
    const errMsg = (res.data as { detail?: string })?.detail || '请求失败';
    throw new Error(`${res.statusCode}: ${errMsg}`);
  }
  return res.data as T;
}
