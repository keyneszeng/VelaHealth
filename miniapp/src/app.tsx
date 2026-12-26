import { PropsWithChildren } from 'react';
import { View } from '@tarojs/components';

export default function App({ children }: PropsWithChildren) {
  return <View>{children}</View>;
}
